"""
Tests of the UGREEN port: login, api.cgi bridge, folder chooser, mount check.

No network and no Apple account needed. Run with Python 3.12:

    python3.12 -m unittest discover -s ugreen/tests

NAS folders must lie below /volume*, so the tests create /volumetest-<pid>
and need permission for that (root, as in the container build check). With
ICS_TEST_VOLUME an existing, writable folder below /volume* is used instead.
"""
import http.client
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.parse

UGREEN = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
SRC = os.environ.get("ICS_PKG_DIR") or os.path.join(os.path.dirname(UGREEN), "spk", "icloudsync", "src")
API = "/webman/3rdparty/iCloudSync/api.cgi"
PASSWORD = "correct horse"
PORT = 18099


class ServerTest(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        base = os.environ.get("ICS_TEST_VOLUME") or "/volumetest-%d" % os.getpid()
        os.makedirs(base, exist_ok=True)
        cls.volume = tempfile.mkdtemp(dir=base)
        cls.base = None if os.environ.get("ICS_TEST_VOLUME") else base
        cls.nas = os.path.join(cls.volume, "My Cloud")       # mounted
        cls.unmounted = os.path.join(cls.volume, "other")    # exists, but is not a mount
        for d in ("Photos", ".hidden", "@eaDir", "#recycle"):
            os.makedirs(os.path.join(cls.nas, d))
        os.makedirs(cls.unmounted)
        os.symlink("/etc", os.path.join(cls.nas, "link"))
        cls.mountinfo = os.path.join(cls.tmp, "mountinfo")
        cls.mount(True)
        cls.env = dict(os.environ, SYNOPKG_PKGVAR=os.path.join(cls.tmp, "config"),
                       ICS_MOUNTINFO=cls.mountinfo, ICS_PORT=str(PORT), ICS_PKG_DIR=SRC,
                       ICS_PLATFORM="container", ICS_LANG="")
        cls.log = os.path.join(cls.tmp, "log")
        cls.start()
        with open(cls.log) as f:
            cls.code = re.search(r"Setup code: (\S+)", f.read()).group(1)
        cls.cookie = ""
        # The first password: refused without the code, then set
        cls.first = [cls.request("POST", "/auth/setup", {"code": c, "password": p})[1].get("error")
                     for c, p in (("wrong", PASSWORD), (cls.code, "short"))]
        status, data, headers = cls.request("POST", "/auth/setup", {"code": cls.code, "password": PASSWORD})
        assert status == 200, data
        cls.set_cookie = headers["Set-Cookie"]
        cls.cookie = cls.set_cookie.split(";")[0]

    @classmethod
    def tearDownClass(cls):
        cls.stop()
        shutil.rmtree(cls.tmp)
        shutil.rmtree(cls.base or cls.volume)

    @classmethod
    def mount(cls, there):
        with open(cls.mountinfo, "w") as f:
            f.write("1 0 0:1 / / rw - overlay overlay rw\n")
            if there:
                f.write("2 1 8:1 / %s rw - ext4 /dev/sda1 rw\n" % cls.nas.replace(" ", "\\040"))

    @classmethod
    def start(cls):
        with open(cls.log, "a") as log:
            cls.proc = subprocess.Popen([sys.executable, os.path.join(UGREEN, "server.py")],
                                        env=cls.env, stdout=log, stderr=log)
        for _ in range(100):
            try:
                if cls.request("GET", "/healthz")[0] == 200:
                    return
            except OSError:
                pass
            time.sleep(0.1)
        with open(cls.log) as f:
            raise RuntimeError("server did not start:\n" + f.read())

    @classmethod
    def stop(cls):
        cls.proc.terminate()
        return cls.proc.wait(timeout=15)

    @classmethod
    def request(cls, method, path, form=None, **headers):
        """Returns (status, parsed JSON or bytes, headers)."""
        conn = http.client.HTTPConnection("127.0.0.1", PORT, timeout=30)
        headers = {k.replace("_", "-"): v for k, v in headers.items()}
        if "Cookie" not in headers and getattr(cls, "cookie", ""):
            headers["Cookie"] = cls.cookie
        body = None
        if form is not None:
            body = urllib.parse.urlencode(form)
            headers.setdefault("Content-Type", "application/x-www-form-urlencoded")
        conn.request(method, path, body, headers)
        r = conn.getresponse()
        data = r.read()
        conn.close()
        if r.headers.get("Content-Type", "").startswith("application/json"):
            data = json.loads(data)
        return r.status, data, r.headers

    def api(self, **form):
        status, data, _ = self.request("POST", API, form)
        self.assertEqual(status, 200)
        return data

    def lib(self, code):
        """Run code against upstream's lib in a fresh process, as the scheduler would."""
        prefix = "import sys; sys.path[:0] = [%r, %r]\n" % (
            os.path.join(SRC, "lib"), os.path.join(SRC, "lib", "vendor"))
        env = dict(self.env, ICS_MACHINE_ID_FILE=os.path.join(self.tmp, "config", "machine-id"))
        return subprocess.run([sys.executable, "-c", prefix + code], env=env, check=True,
                              capture_output=True, text=True).stdout.strip()

    # login

    def test_setup_needs_code_and_long_password(self):
        self.assertEqual(self.first, ["wrong_code", "password_too_short"])
        status, data, _ = self.request("POST", "/auth/setup", {"code": self.code, "password": "another password"})
        self.assertEqual((status, data["error"]), (403, "already_set_up"))

    def test_cookie_attributes(self):
        self.assertIn("HttpOnly", self.set_cookie)
        self.assertIn("SameSite=Strict", self.set_cookie)

    def test_nothing_without_session(self):
        for cookie in ("", "ics_session=9999999999.aa.bb", self.cookie[:-1] + ("0" if self.cookie[-1] != "0" else "1")):
            for method, path in (("GET", API + "?method=status&action=get"), ("POST", API), ("POST", "/folders"),
                                 ("GET", "/web/shim.js"), ("POST", "/auth/logout")):
                status = self.request(method, path, {} if method == "POST" else None, Cookie=cookie)[0]
                self.assertEqual(status, 401, (path, cookie))

    def test_user_cannot_be_set_by_header(self):
        status = self.request("GET", API + "?method=status&action=get", None, Cookie="",
                              ICS_AUTH_USER="admin", X_Syno_User="admin", Remote_User="admin")[0]
        self.assertEqual(status, 401)

    def test_foreign_origin_refused(self):
        # Same address, other port: another app on the same NAS
        status = self.request("POST", API, {"method": "status", "action": "get"}, Origin="http://127.0.0.1:9999")[0]
        self.assertEqual(status, 403)
        status = self.request("POST", API, {"method": "status", "action": "get"}, Origin="http://127.0.0.1:%d" % PORT)[0]
        self.assertEqual(status, 200)

    def test_static_files_stay_inside(self):
        for path in ("/web/../server.py", "/web/%2e%2e/server.py", "/web/..%2fserver.py",
                     "/webman/3rdparty/iCloudSync/images/../api.cgi"):
            self.assertEqual(self.request("GET", path)[0], 404, path)

    # api.cgi

    def test_api_round_trip(self):
        data = self.api(method="status", action="get")
        self.assertTrue(data["success"])
        self.assertTrue(self.api(method="account", action="list")["data"]["is_admin"])

    def test_writes_need_post(self):
        status, data, _ = self.request("GET", API + "?method=account&action=remove&account_id=x")
        self.assertFalse(data["success"])

    def test_log_export_is_a_zip(self):
        status, data, headers = self.request("GET", API + "?method=log_export")
        self.assertEqual(headers["Content-Type"], "application/zip")
        self.assertEqual(data[:2], b"PK")
        self.assertEqual(len(data), int(headers["Content-Length"]))

    # folders

    def test_folder_chooser(self):
        top = self.request("POST", "/folders", {"path": ""})[1]["data"]["folders"]
        self.assertEqual([f["path"] for f in top], [self.nas])
        names = [f["name"] for f in self.request("POST", "/folders", {"path": self.nas})[1]["data"]["folders"]]
        self.assertIn("Photos", names)
        for hidden in (".hidden", "@eaDir", "#recycle", "link"):
            self.assertNotIn(hidden, names)
        for path in ("/etc", self.unmounted, self.nas + "/../other", self.nas + "/link"):
            self.assertFalse(self.request("POST", "/folders", {"path": path})[1]["success"], path)

    def test_create_folder(self):
        create = lambda name, path=self.nas: self.request(
            "POST", "/folders", {"action": "create", "path": path, "name": name})[1]
        self.assertTrue(create("Neu")["success"])
        self.assertTrue(os.path.isdir(os.path.join(self.nas, "Neu")))
        self.assertEqual(create("Neu")["error"], "exists")
        for name in ("../x", "", "..", ".x"):
            self.assertFalse(create(name)["success"], name)
        self.assertFalse(create("x", self.unmounted)["success"])

    def test_target_validation(self):
        check = lambda path: self.api(method="config", action="validate_path", path=path)["data"]
        self.assertTrue(check(self.nas + "/Photos/new/deep")["writable"])
        for path in (self.unmounted, "/etc", self.nas + "/link/x", self.nas + "/../other"):
            self.assertFalse(check(path)["writable"], path)

    def test_unmounted_target_is_never_resolved(self):
        """A missing mount must stop a sync, not look like an empty folder."""
        code = "import sync_engine; print(sync_engine._resolve_target_dir(%r))"
        target = self.nas + "/Photos"
        self.assertEqual(self.lib(code % target), target)
        self.mount(False)
        try:
            self.assertTrue(self.lib(code % target).startswith("__INVALID_VOLUME__:"))
            self.assertDriveRefuses(target)
        finally:
            self.mount(True)

    def assertDriveRefuses(self, target):
        out = self.lib(
            "import config_manager as c, drive_engine as d\n"
            "a = c.add_account('t@example.com', owner='admin')['id']\n"
            "s = dict(c.drive_defaults(), enabled=True, target_dir=%r, mode='two_way', local_delete='trash')\n"
            "c.save_drive_settings(a, s)\n"
            "p = d.run_drive(a)\n"
            "print(p.status, d._local_changes(a, s, None))\n"
            "c.remove_account(a)" % target)
        self.assertEqual(out, "error False")

    # restart

    def test_restart_keeps_session_and_secrets(self):
        token = self.lib("import config_manager as c; print(c.encrypt_secret('x', 'geheim'))")
        self.assertEqual(self.stop(), 0)
        self.start()
        self.assertEqual(self.api(method="status", action="get")["success"], True)
        self.assertEqual(self.lib("import config_manager as c; print(c.decrypt_secret('x', %r))" % token), "geheim")
        mode = os.stat(os.path.join(self.tmp, "config", "auth.json")).st_mode & 0o777
        self.assertEqual(mode, 0o600)


if __name__ == "__main__":
    unittest.main()
