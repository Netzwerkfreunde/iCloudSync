"""
Tests of the UGREEN port: login, NAS users, api.cgi bridge, folder chooser,
mount check. UGOS is played by a small server of our own (FakeUgos).

No network and no Apple account needed. Run with Python 3.12:

    python3.12 -m unittest discover -s ugreen/tests

NAS folders must lie below /volume*, so the tests create /volumetest-<pid>
and need permission for that (root, as in the container build check). With
ICS_TEST_VOLUME an existing, writable folder below /volume* is used instead.
"""
import base64
import http.client
import http.server
import json
import os
import re
import shutil
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.parse

UGREEN = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
SRC = os.environ.get("ICS_PKG_DIR") or os.path.join(os.path.dirname(UGREEN), "spk", "icloudsync", "src")
API = "/webman/3rdparty/iCloudSync/api.cgi"
PASSWORD = "correct horse"
PORT = 18099


class Base(unittest.TestCase):
    """A running server with one mounted and one unmounted folder."""
    port = PORT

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
        cls.mounts = [cls.nas]
        extra = cls.extra_env()
        cls.mount(True)
        cls.env = dict(os.environ, SYNOPKG_PKGVAR=os.path.join(cls.tmp, "config"),
                       ICS_MOUNTINFO=cls.mountinfo, ICS_PORT=str(cls.port), ICS_PKG_DIR=SRC,
                       ICS_PLATFORM="container", ICS_LANG="", **extra)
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
    def extra_env(cls):
        return {}

    @classmethod
    def tearDownClass(cls):
        cls.stop()
        shutil.rmtree(cls.tmp)
        shutil.rmtree(cls.base or cls.volume)

    @classmethod
    def mount(cls, there):
        with open(cls.mountinfo, "w") as f:
            f.write("1 0 0:1 / / rw - overlay overlay rw\n")
            for m in cls.mounts if there else ():
                f.write("2 1 8:1 / %s rw - ext4 /dev/sda1 rw\n" % m.replace(" ", "\\040"))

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
    def request(cls, method, path, form=None, plain=False, **headers):
        """Returns (status, parsed JSON or bytes, headers)."""
        if plain:
            conn = http.client.HTTPConnection("127.0.0.1", cls.port, timeout=30)
        else:
            conn = http.client.HTTPSConnection("127.0.0.1", cls.port, timeout=30,
                                               context=ssl._create_unverified_context())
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



class ServerTest(Base):

    # login

    def test_setup_needs_code_and_long_password(self):
        self.assertEqual(self.first, ["wrong_code", "password_too_short"])
        status, data, _ = self.request("POST", "/auth/setup", {"code": self.code, "password": "another password"})
        self.assertEqual((status, data["error"]), (403, "already_set_up"))

    def test_cookie_attributes(self):
        self.assertIn("HttpOnly", self.set_cookie)
        self.assertIn("SameSite=Strict", self.set_cookie)
        self.assertIn("; Secure", self.set_cookie)

    def test_second_container_on_the_same_nas(self):
        """Browsers send the cookies of all ports; each container has its own."""
        name, value = self.cookie.split("=", 1)
        self.assertRegex(name, "^ics_session_[0-9a-f]{8}$")
        both = "ics_session_00000000=of.the.other.one.x; %s; ics_session=old" % self.cookie
        self.assertEqual(self.request("POST", API, {"method": "status", "action": "get"}, Cookie=both)[0], 200)
        other = "ics_session_00000000=" + value
        self.assertEqual(self.request("POST", API, {"method": "status", "action": "get"}, Cookie=other)[0], 401)

    def test_plain_http_is_redirected(self):
        status, _, headers = self.request("GET", "/", plain=True)
        self.assertEqual((status, headers["Location"]), (307, "https://127.0.0.1:%d/" % self.port))
        status, data, _ = self.request("POST", "/auth/login", {"password": PASSWORD}, plain=True)
        self.assertEqual((status, data["error"]), (403, "https_required"))
        self.assertEqual(self.request("GET", "/healthz", plain=True)[0], 200)

    def test_no_big_requests_before_sign_in(self):
        """Refused by the announced length, nothing of it is read."""
        for path in ("/folders", "/auth/login", API):
            conn = http.client.HTTPSConnection("127.0.0.1", self.port, timeout=10,
                                               context=ssl._create_unverified_context())
            conn.putrequest("POST", path)
            conn.putheader("Content-Length", str(1024 * 1024))
            conn.endheaders()
            self.assertEqual(conn.getresponse().status, 413)
            conn.close()
        self.assertEqual(self.request("POST", "/folders", {"path": "x" * 200000})[0], 200)
        self.assertEqual(self.request("POST", "/folders", {"path": ""}, Cookie="")[0], 401)

    def test_silent_client_blocks_nobody(self):
        import socket
        with socket.create_connection(("127.0.0.1", self.port)), \
                socket.create_connection(("127.0.0.1", self.port)) as half:
            half.sendall(b"\x16")
            self.assertEqual(self.request("GET", "/healthz")[0], 200)

    def test_no_nas_login_without_homes(self):
        self.assertFalse(self.request("GET", "/auth/state")[1]["nas"])
        status, data, _ = self.request("POST", "/auth/nas", {"username": "x", "password": "y"})
        self.assertEqual((status, data["error"]), (403, "failed"))

    def test_nothing_without_session(self):
        name = self.cookie.split("=")[0]
        for cookie in ("", name + "=9999999999.aa.bb", name + "=YWRtaW4.0.9999999999.aa.bb", self.cookie[:-1] + ("0" if self.cookie[-1] != "0" else "1")):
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
        status = self.request("POST", API, {"method": "status", "action": "get"}, Origin="https://127.0.0.1:%d" % self.port)[0]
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


class InnerHost(http.server.BaseHTTPRequestHandler):
    """A device in the local network that answers with something private."""
    hits = []

    def do_POST(self):
        self.hits.append(self.path)
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        self.send_response(403 if self.path == "/deny" else 302 if self.path == "/moved" else 200)
        self.send_header("Location", "/private")
        self.send_header("Content-Length", "7")
        self.end_headers()
        self.wfile.write(b"private")

    do_GET = do_POST

    def log_message(self, *args):
        pass


class FakeUgos(http.server.BaseHTTPRequestHandler):
    """Answers like UGOS 1.22. Decrypts with openssl, not with our own code."""
    USERS = {  # name: (password, fields of the login answer)
        "Chef": ("chef-geheim", {"role": "admin"}),
        "anna": ("anna-geheim-ü", {"role": "users"}),
        "bert": ("bert-geheim", {"role": "users"}),
        "otto": ("otto-geheim", {"role": "users", "enable_otp": True}),
        "force": ("force-geheim", {"role": "users", "enable_force_otp": True}),
        "heimlos": ("heimlos-geheim", {"role": "users"}),
        "alt": ("alt-geheim", {"role": "users", "password_expire": True}),
    }
    key = None
    logouts = []
    logins = []

    def log_message(self, *args):
        pass

    def answer(self, code, data=None, **headers):
        body = json.dumps({"code": code, "msg": "x", "data": data}).encode()
        self.send_response(200)
        for k, v in headers.items():
            self.send_header(k.replace("_", "-"), v)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def success(self, name):
        self.answer(200, dict(self.USERS[name][1], token="token-" + name, username=name))

    def do_PUT(self):
        self.logouts.append(self.path)
        if "token-bert" in self.path:
            self.answer(1024)
        elif "token-Chef" in self.path:
            self.wfile.write(b"no HTTP at all " + self.path.encode())
            self.close_connection = True
        else:
            self.answer(200)

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.path == "/ugreen/v1/verify/check":
            public = subprocess.run(["openssl", "pkey", "-in", self.key, "-pubout"],
                                    capture_output=True, check=True, text=True).stdout
            # UGOS's wrong label for this format
            public = public.replace("PUBLIC KEY", "RSA PUBLIC KEY")
            return self.answer(200, {}, X_Rsa_Token=base64.b64encode(public.encode()).decode())
        if self.path == "/ugreen/v1/verify/code/login":
            if (body["token_id"], body["code"]) != ("pending-otto", "123456"):
                return self.answer(1010)
            return self.success("otto")
        name = {n.lower(): n for n in self.USERS}.get(body["username"].lower())
        self.logins.append(body["username"])
        password = subprocess.run(["openssl", "pkeyutl", "-decrypt", "-inkey", self.key],
                                  input=base64.b64decode(body["password"]), capture_output=True,
                                  check=True).stdout.decode()
        if name is None or password != self.USERS[name][0]:
            return self.answer(1003)
        if name in ("otto", "force"):
            return self.answer(200, dict(self.USERS[name][1], token="pending-" + name))
        self.success(name)


class NasUserTest(Base):
    port = PORT + 1

    @classmethod
    def extra_env(cls):
        FakeUgos.key = os.path.join(cls.tmp, "ugos.pem")
        subprocess.run(["openssl", "genrsa", "-out", FakeUgos.key, "2048"], check=True, capture_output=True)
        cls.ugos = http.server.ThreadingHTTPServer(("127.0.0.1", 0), FakeUgos)
        threading.Thread(target=cls.ugos.serve_forever, daemon=True).start()
        cls.homes = os.path.join(cls.volume, "@home")
        for user in ("Chef", "anna", "bert", "otto", "force", "alt"):
            os.makedirs(os.path.join(cls.homes, user, "Bilder"))
        os.symlink(os.path.join(cls.homes, "bert"), os.path.join(cls.homes, "anna", "zu-bert"))
        cls.mounts.append(cls.homes)
        # State from before NAS users: one account and settings of "admin"
        config = os.path.join(cls.tmp, "config")
        os.makedirs(os.path.join(config, "accounts", "alt1"))
        cls.old_target = os.path.join(cls.homes, "Chef", "iCloud-Sync", "Photos")
        with open(os.path.join(config, "config.json"), "w") as f:
            json.dump({"accounts": [{"id": "alt1", "apple_id": "c@example.com", "owner": "admin",
                                     "status": "authenticated"}],
                       "user_notifications": {"admin": {"email": {"enabled": False}}}}, f)
        with open(os.path.join(config, "accounts", "alt1", "sync_config.json"), "w") as f:
            json.dump({"target_dir": cls.old_target}, f)
        return {"ICS_HOMES": cls.homes, "ICS_ADMIN_USER": "Chef",
                "ICS_UGOS_URL": "http://127.0.0.1:%d" % cls.ugos.server_port}

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        cls.ugos.shutdown()
        cls.ugos.server_close()

    def sign_in(self, name, password=None, **headers):
        """Returns (error, cookie)."""
        password = password or FakeUgos.USERS[name][0]
        _, data, h = self.request("POST", "/auth/nas", {"username": name, "password": password},
                                  Cookie="", **headers)
        return data.get("error"), h.get("Set-Cookie", "").split(";")[0], data

    def as_user(self, name):
        error, cookie, _ = self.sign_in(name)
        self.assertIsNone(error)
        return lambda path, form: self.request("POST", path, form, Cookie=cookie)[1]

    def env_user(self, cookie):
        data = self.request("GET", "/web/env.js", Cookie=cookie)[1]
        return json.loads(data[len(b"window.ICS_ENV = "):-1])["user"]

    def test_sign_in(self):
        error, cookie, _ = self.sign_in("chef", "chef-geheim")
        self.assertIsNone(error)
        self.assertEqual(self.env_user(cookie), "Chef")  # UGOS's spelling, not what was typed
        self.assertTrue(any("token=token-Chef" in p for p in FakeUgos.logouts))
        self.assertIn("nas", self.request("GET", "/auth/state")[1])

    def test_refusals(self):
        for name, error in (("force", "ugos_needs_setup"), ("alt", "ugos_needs_setup"), ("heimlos", "no_home")):
            result = self.sign_in(name)
            self.assertEqual(result[:2], (error, ""), name)
        self.assertEqual(self.sign_in("nobody", "x")[:2], ("wrong_nas_login", ""))

    def notify_test(self, call, channel, **settings):
        data = call(API, {"method": "notify", "action": "test", "channel": channel,
                          "settings": json.dumps({channel: settings})})
        return data["success"], (data.get("error") or {}).get("message", "")

    def test_notifications_and_the_local_network(self):
        inner = http.server.ThreadingHTTPServer(("127.0.0.1", 0), InnerHost)
        threading.Thread(target=inner.serve_forever, daemon=True).start()
        self.addCleanup(inner.server_close)
        self.addCleanup(inner.shutdown)
        port = inner.server_port
        url = "http://127.0.0.1:%d" % port
        InnerHost.hits.clear()
        anna = self.as_user("anna")
        answers = {self.notify_test(anna, "webhook", enabled=True, url=u)
                   for u in (url + "/ok", url + "/deny", "http://localhost:%d/" % port,
                             "http://[::ffff:127.0.0.1]:%d/" % port, "http://127.0.0.1:9/")}
        # A closed port and an open one look the same
        answers |= {self.notify_test(anna, "email", enabled=True, host="127.0.0.1", port=p,
                                     security=s, recipients="a@example.com")
                    for p in (port, 9) for s in ("none", "ssl")}
        self.assertEqual(len(answers), 1, answers)
        self.assertFalse(answers.pop()[0])
        self.assertEqual(InnerHost.hits, [])
        chef = self.as_user("Chef")
        self.assertEqual(self.notify_test(chef, "webhook", enabled=True, url=url + "/ok"), (True, ""))
        # Never the answer itself, and redirects are not followed
        self.assertEqual(self.notify_test(chef, "webhook", enabled=True, url=url + "/deny"),
                         (False, "RuntimeError: HTTP 403"))
        self.assertEqual(self.notify_test(chef, "webhook", enabled=True, url=url + "/moved"),
                         (False, "RuntimeError: HTTP 302"))
        self.assertEqual(InnerHost.hits, ["/ok", "/deny", "/moved"])

    def test_public_addresses(self):
        self.assertEqual(self.lib("""
import net_guard
print([a for a in ("8.8.8.8", "2001:4860:4860::8888", "127.0.0.1", "10.0.0.1", "192.168.1.1", "172.17.0.1",
                   "169.254.1.1", "100.64.0.1", "0.0.0.0", "224.0.0.1", "::1", "fe80::1%eth0", "fd00::1",
                   "::ffff:192.168.1.1", "64:ff9b::c0a8:101", "2002:c0a8:101::1", "x") if net_guard.is_public(a)])
"""), "['8.8.8.8', '2001:4860:4860::8888']")

    def test_links_out_of_the_target_folder(self):
        """anna's target folder holds links into bert's home."""
        target = os.path.join(self.homes, "anna", "Links")
        private = os.path.join(self.homes, "bert", "privat")
        os.makedirs(os.path.join(target, "iCloud Drive"))
        os.makedirs(os.path.join(target, "echt"))
        os.makedirs(private)
        secret = os.path.join(private, "steuer.pdf")
        with open(secret, "w") as f:
            f.write("geheim")
        os.utime(secret, (1.7e9, 1.7e9))
        os.symlink(private, os.path.join(target, "Urlaub"))
        os.symlink(private, os.path.join(target, "iCloud Drive", "Arbeit"))
        os.symlink(secret, os.path.join(target, "echt", "b.jpg.part"))
        os.symlink(secret, os.path.join(target, ".icloudphotos_write_test"))
        out = self.lib("""
import os, drive_engine, drive_local, path_guard, sync_engine
from drive_client import ROOT
from drive_manifest import DriveManifest
T = %r
class Answer:
    status_code = 200
    def raise_for_status(self): pass
    def iter_content(self, chunk_size): yield b"von anna"
class Session:
    def get(self, *a, **k): return Answer()
def refused(f, *a):
    try: f(*a)
    except path_guard.UnsafePath: return True
    return False
m = DriveManifest("links1")
m.put_folder("FOLDER::z::1", "1", ROOT, "Arbeit", None)
m.commit()
class Everything:
    def state(self, f): return drive_engine.SYNC
print(refused(sync_engine._download_file, "u", T + "/Urlaub/a.jpg", T, Session()),
      refused(sync_engine._download_file, "u", T + "/Urlaub/2026/a.jpg", T, Session()),
      sync_engine._download_file("u", T + "/echt/2026/a.jpg", T, Session()),
      sync_engine._download_file("u", T + "/echt/b.jpg", T, Session()),
      sync_engine._writable(T),
      sync_engine._apply_photo_date(T + "/Urlaub/steuer.pdf", 1000, T),
      refused(drive_engine._join, T, "iCloud Drive/Arbeit/x"),
      len(drive_local.scan(m, Everything(), T).new_files))
""" % target)
        self.assertEqual(out, "True True True True True False True 0")
        self.assertEqual(os.listdir(private), ["steuer.pdf"])
        with open(secret) as f:
            self.assertEqual(f.read(), "geheim")
        self.assertEqual(os.path.getmtime(secret), 1.7e9)
        with open(os.path.join(target, "echt", "b.jpg")) as f:
            self.assertEqual(f.read(), "von anna")

    def test_folder_inside_a_shared_folder(self):
        """Upstream issue #3: Apple answers HTTP 400 for these folders."""
        self.assertEqual(self.lib("""
import json
from drive_client import DriveClient, DriveError
from pyicloud_ipd.exceptions import PyiCloudAPIResponseException
asked = []
class Answer:
    status_code = 200
    def __init__(self, ids): self.ids = ids
    def json(self): return [{"drivewsid": i, "items": [], "status": "OK"} for i in self.ids]
class Session:
    def post(self, url, params, data, timeout):
        ids = [f["drivewsid"] for f in json.loads(data)]
        asked.extend(ids)
        if any("bad" in i or "SHARED" in i for i in ids):
            raise PyiCloudAPIResponseException("Bad Request", 400)
        return Answer(ids)
d = DriveClient.__new__(DriveClient)
d._session, d._params, d._drivews = Session(), {}, "https://x"
print(sorted(d.folders(["FOLDER::z::1", "FOLDER_IN_SHARED_FOLDER::z::2", "FOLDER::z::bad"])),
      any("SHARED" in i for i in asked))
"""), "['FOLDER::z::1'] False")

    def test_empty_file(self):
        """Upstream issue #7: files of 0 bytes were never created."""
        self.assertEqual(self.lib("""
import os, tempfile, drive_guard
from drive_client import DriveClient
d = DriveClient.__new__(DriveClient)
d._dl = None  # nothing to request
with tempfile.TemporaryDirectory() as t:
    part = os.path.join(t, "x.part")
    package = d.download({"docwsid": "x", "name": "a", "size": 0}, part, url=("https://x", False))
    print(package, os.path.getsize(part), drive_guard.suspicious(part, "a.jpg"))
"""), "False 0 None")

    def test_file_icloud_does_not_hand_out(self):
        """Upstream issue #8: NOT_FOUND is final, other errors stay errors."""
        self.assertEqual(self.lib("""
from drive_client import DriveClient, NotDownloadable
from pyicloud_ipd.exceptions import PyiCloudAPIResponseException
d = DriveClient.__new__(DriveClient)
asked = []
def answer(code):
    def call(fn):
        asked.append(code)
        raise PyiCloudAPIResponseException("no", code)
    return call
item = {"docwsid": "x", "name": "a", "size": 5}
for code, ask in (("NOT_FOUND", lambda: d.download(item, "/nonexistent/x.part")),
                  ("OTHER", lambda: d.download_url(item))):
    d._docws_call = answer(code)
    try:
        ask()
    except NotDownloadable:
        print("skipped", end=" ")
    except PyiCloudAPIResponseException:
        print("error", end=" ")
print(asked)
"""), "skipped error ['NOT_FOUND', 'OTHER']")

    def test_new_links_for_the_shared_library(self):
        """Someone else's Shared Library is only in the shared database."""
        self.assertEqual(self.lib("""
import json
from types import SimpleNamespace as N
from pyicloud_ipd.services.photos import PhotoAsset, PhotosService
class Session:
    def post(self, url, params, data, headers):
        zone = json.loads(data)["zoneID"]
        print(url.split("/")[-3], zone["zoneName"], zone["ownerRecordName"])
        return N(json=lambda: {"records": [{"recordName": "a", "fields": {
            "resOriginalRes": {"value": {"downloadURL": "https://new"}}}}]})
s = PhotosService.__new__(PhotosService)
s.session, s.params, s._primary_zone = Session(), {}, {"zoneName": "PrimarySync"}
s._service_endpoint, s._shared_endpoint = "https://x/private", "https://x/shared"
zone = {"zoneName": "SharedSync-1", "ownerRecordName": "_owner"}
for in_shared_db, z in ((True, zone), (False, zone), (True, None)):
    s._shared_library_uses_shared_db = in_shared_db
    print(s.batch_refresh_photo_urls([PhotoAsset({"recordName": "a"})], zone_id=z))
""").split("\n"), ["shared SharedSync-1 _owner", "{'a': 'https://new'}",
                 "private SharedSync-1 _owner", "{'a': 'https://new'}",
                 "private PrimarySync _defaultOwner", "{'a': 'https://new'}"])

    def test_long_shared_library(self):
        """All photos, each page read once, no gap after an error."""
        self.assertEqual(self.lib("""
from pyicloud_ipd.services.photos import PhotosService, PhotoAlbum
N = 12345
records = []
for i in range(N):
    records.append({"recordType": "CPLMaster", "recordName": "m%d" % i, "fields": {}})
    records.append({"recordType": "CPLAsset", "recordName": "a%d" % i,
                    "fields": {"masterRef": {"value": {"recordName": "m%d" % i}}}})
records.insert(0, records.pop(1))  # the asset can come first
SIZE = 199  # odd: pairs are split between pages
asked, broken, index = [], set(), [None]
def query(payload, path=""):
    if "batch" in payload:
        return {"batch": [{"records": index[0]}]}
    at = int(payload.get("continuationMarker", 0))
    asked.append(at)
    if at in broken:
        broken.discard(at)
        return {"error": "busy"}
    if at == 199 and asked.count(199) == 1:  # an empty page is not the end
        return {"records": [], "continuationMarker": "0199"}
    data = {"records": records[at:at + SIZE]}
    if at + SIZE < len(records):
        data["continuationMarker"] = str(at + SIZE)
    return data
s = PhotosService.__new__(PhotosService)
s._shared_query, s._shared_library_uses_shared_db = query, True
def album():
    return PhotoAlbum(s, "All Photos", album_type="all", zone_id={"zoneName": "SharedSync-1"})
a = album()
print(a.sequential, a.photo_count == N, len(asked) > 100)
asked.clear(); index[0] = [{"fields": {"itemCount": {"value": 7}}}]
print(album().photo_count, asked)  # the count from Apple's index: no page read
asked.clear(); broken.add(199 * 40)
ids, errors = [], 0
while True:
    try:
        photos = a.photos(limit=400, offset=len(ids))
    except Exception:
        errors += 1
        continue
    if not photos:
        break
    ids += [p.id for p in photos]
print(ids == ["m%d" % i for i in range(N)], errors, len(asked) - len(set(asked)))
print([p.id for p in album().photos(limit=2, offset=0, direction="DESCENDING")],
      [p.id for p in album().photos(limit=2, offset=500)])
"""), "True True True\n7 []\nTrue 1 2\n['m12344', 'm12343'] ['m500', 'm501']")

    def test_shared_query_renews_the_web_session(self):
        self.assertEqual(self.lib("""
from types import SimpleNamespace as N
import pyicloud_ipd.services.photos as photos
answers = [N(status_code=401, json=lambda: {"error": "x"}), N(status_code=200, json=lambda: {"records": [{}]})]
photos._RawSession = N(request=lambda *a, **k: answers.pop(0))
s = photos.PhotosService.__new__(photos.PhotosService)
s.params, s._shared_endpoint = {}, "https://x/shared"
s.session = N(service=N(refresh_web_session=lambda: print("renewed")))
s._check_cloudkit_adp = lambda data: None
print(s._shared_query({}))
"""), "renewed\n{'records': [{}]}")

    def test_release_candidate_is_older_than_its_release(self):
        self.assertEqual(self.lib("""
from handlers.update import _parse_version as v
order = ["", "0.9.9", "1.0.7", "1.0.8-rc1", "1.0.8-rc2", "v1.0.8", "1.0.9-rc1", "1.0.10"]
print(sorted(reversed(order), key=v) == order, v("v1.0.8") == v("1.0.8"))
"""), "True True")

    def test_password_without_pasted_spaces(self):
        """Spaces copied along at the start or end are removed, those inside stay."""
        self.assertEqual(self.lib("""
import os
os.environ["ICS_DSM_USER"] = "admin"
import icloud_client
from handlers import auth
def client(account_id, apple_id, password):
    print([apple_id, password])
    class C:
        def login(self): return {"success": False, "error": "no"}
    return C()
icloud_client.get_client = client
class P(dict):
    getvalue = dict.get
for p in (" a b ", "  "):
    print(auth._login(P(apple_id=" x@example.org ", password=p))["error"]["code"])
"""), "['x@example.org', 'a b']\n202\n201")

    def test_only_apple_addresses(self):
        """urllib and requests must agree on the host that is asked."""
        with open(os.path.join(SRC, "app", "api.cgi")) as f:
            source = f.read()
        part = source[source.index("def _is_icloud_url"):source.index("def _image_type")]
        self.assertEqual(self.lib("import re, urllib.parse\n" + part + r"""
good = ["https://cvws.icloud-content.com/B/a%20b?o=1&e=2&f=x@y", "https://cvws.icloud-content.com.cn:443/a"]
bad = ["https://nas:9443\\@x.icloud-content.com/", "https://nas\\.icloud-content.com/",
       "https://nas@x.icloud-content.com/", "https://x.icloud-content.com:8443/", "http://x.icloud-content.com/",
       "https://nas/@x.icloud-content.com", "https://nas#.icloud-content.com", "https://nas\t.icloud-content.com/",
       "https://icloud-content.com.evil.example/", "https://x.icloud-content.com:x/", ""]
print([_is_icloud_url(u) for u in good], any(_is_icloud_url(u) for u in bad))
"""), "[True, True] False")

    def test_immich_key_stays_with_its_server(self):
        self.assertEqual(self.lib("""
import http.server, threading, immich_client
seen = {}
class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        seen[self.server.name + self.path] = self.headers.get("x-api-key")
        if self.path == "/api/away" or self.path == "/api/here":
            port = b.server_port if self.path == "/api/away" else a.server_port
            self.send_response(302)
            self.send_header("Location", "http://127.0.0.1:%d/end" % port)
            self.end_headers()
        else:
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"{}")
    def log_message(self, *args):
        pass
a, b = (http.server.HTTPServer(("127.0.0.1", 0), H) for _ in range(2))
a.name, b.name = "a", "b"
for s in (a, b):
    threading.Thread(target=s.serve_forever, daemon=True).start()
c = immich_client.ImmichClient("http://127.0.0.1:%d" % a.server_port, "key")
c._request("GET", "/away"), c._request("GET", "/here")
print(seen["a/api/away"], seen["b/end"], seen["a/end"])
"""), "key None key")

    def test_immich_upload_reads_from_disk(self):
        """A big video must not be loaded into memory; retries send it whole."""
        self.assertEqual(self.lib("""
import cgi, hashlib, http.server, os, resource, tempfile, threading, warnings
import immich_client
SIZE = 300 * 1024 * 1024
seen = []
class H(http.server.BaseHTTPRequestHandler):
    def do_POST(self):
        left, h = int(self.headers["Content-Length"]), hashlib.sha1()
        if not seen:
            seen.append("dropped")
            self.connection.close()
            return
        head = b""
        while not head.endswith(b"\\r\\n\\r\\n") or b"assetData" not in head:
            head += self.rfile.read(1)
        tail = len(b"\\r\\n--") + len(self.headers.get_boundary()) + len(b"--\\r\\n")
        rest = left - len(head) - tail
        size = rest
        while rest:
            d = self.rfile.read(min(rest, 1 << 20)); h.update(d); rest -= len(d)
        end = self.rfile.read(tail)
        seen.append((size == SIZE, h.hexdigest() == self.headers["x-immich-checksum"],
                     end == ("\\r\\n--%s--\\r\\n" % self.headers.get_boundary()).encode(),
                     b'filename="a b.mov"' in head, b'name="livePhotoVideoId"' in head))
        self.send_response(201); self.end_headers()
        self.wfile.write(b'{"id": "x", "status": "created"}')
    def log_message(self, *a): pass
s = http.server.HTTPServer(("127.0.0.1", 0), H)
threading.Thread(target=s.serve_forever, daemon=True).start()
with tempfile.NamedTemporaryFile() as f:
    f.write(b"start"); f.truncate(SIZE); f.flush()
    sha = immich_client.sha1_file(f.name)
    c = immich_client.ImmichClient("http://127.0.0.1:%d" % s.server_port, "key")
    c.retry_waits = (0, 0)
    before = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    print(c.upload(f.name, "a b.mov", 1000, sha, live_video_id="v"))
    print((resource.getrusage(resource.RUSAGE_SELF).ru_maxrss - before) < 50 * 1024)
print(seen)
"""), "('x', 'created')\nTrue\n['dropped', (True, True, True, True, True)]")

    def test_immich_away_for_a_while(self):
        """The upload goes on when Immich is back; one bad file stops nobody."""
        self.assertEqual(self.lib("""
import immich_client, sync_engine, sync_manifest, config_manager, path_guard
from types import SimpleNamespace as N
E = immich_client.ImmichError
up, away, bad, done, failed = [], [True], {"b"}, [], []
rows = {"One": ["a", "b", "c"], "Two": ["d"]}
class Client:
    def __init__(self, *a): pass
    def server_version(self):
        if away[0]: raise E("connection", "away")
    def bulk_upload_check(self, items): self.server_version(); return {}
    def upload(self, path, *a, **k):
        if path in bad: raise E("connection", "reset")
        return path, "created"
immich_client.ImmichClient = Client
immich_client.sha1_file = lambda p: p
config_manager.decrypt_secret = lambda *a: "key"
config_manager.get_immich_state = lambda a: {}
config_manager.save_immich_state = lambda a, s: print(s["upload_error"], s["uploaded"], s["failed"])
path_guard.check = lambda *a: None
sync_engine.os.path.getsize = lambda p: 1
sync_manifest.immich_pending = lambda a, album: [
    {"record_id": r, "local_path": r, "filename": r, "created": 1, "checksum": r, "size": 1}
    for r in rows[album] if r not in done + failed]
sync_manifest.immich_asset_ids = lambda *a: {}
sync_manifest.immich_mark = lambda a, r, status, **k: (failed if status == "error" else done).append(r)
progress = N(save=lambda: None, save_throttled=lambda: None, warnings=None, current_album="")
u = sync_engine._ImmichUploader("x", {"url": "u", "api_key_enc": "k", "sync_albums": False}, progress, "/")
u.album("One", "photostream"); print(done, bool(u.broken))
u.album("Two", "albums"); print(done, len(u.missed))
away[0] = False
u.finish(); print(done, failed, u.missed)
"""), "[] True\n[] 2\n 3 1\n['a', 'c', 'd'] ['b'] []")

    def test_no_forged_log_entries(self):
        self.assertEqual(self.lib(r"""
import logging, log_utils
f = log_utils.RedactingFormatter()
for br in ("\n", "\r", "\r\n", "\u2028", "\x85", "\x0b"):
    r = logging.LogRecord("drive", 40, "", 0, "Failed: a%s2026-01-01 00:00:00 [ERROR] x@other: forged", (br,), None)
    r.acct = "@mine"
    text = f.format(r) + "\n"
    print(log_utils.filter_text(text, {"other"}, False) == "", len(list(log_utils.split_entries(text.splitlines(True)))), end=" ")
"""), " ".join(["True 1"] * 6))

    def test_move_leaves_links_alone(self):
        old, new = (os.path.join(self.homes, "anna", d) for d in ("Alt", "Neu"))
        private = os.path.join(self.homes, "bert", "album")
        for d in (old, new, private, os.path.join(old, "echt")):
            os.makedirs(d)
        for p in (os.path.join(private, "x.jpg"), os.path.join(old, "echt", "y.jpg")):
            with open(p, "w") as f:
                f.write("x")
        os.symlink(private, os.path.join(old, "Album"))
        self.lib("""
import move_engine, sync_manifest
for r, p in (("1", "Album/x.jpg"), ("2", "echt/y.jpg")):
    sync_manifest.mark_synced("move1", r, "A", p[-5:], %r + "/" + p, checksum="c", size=1, created=0)
move_engine.run_move("move1", %r, %r)
""" % (old, old, new))
        self.assertEqual(os.listdir(private), ["x.jpg"])
        self.assertEqual(os.listdir(new), ["echt"])

    def test_picture_proxy(self):
        """Only pictures, and only from where the address says."""
        self.assertEqual(self.lib("""
import contextlib, importlib.machinery, importlib.util, io, os, requests
loader = importlib.machinery.SourceFileLoader("api", %r)
api = importlib.util.module_from_spec(importlib.util.spec_from_loader("api", loader))
loader.exec_module(api)
def ask(url, status, body):
    class Answer:
        status_code, content, headers = status, body, {"Content-Type": "text/html"}
    def get(url, timeout, allow_redirects=True):
        assert not allow_redirects
        return Answer()
    requests.get = get
    os.environ.update(REQUEST_METHOD="GET", QUERY_STRING="url=" + url)
    raw = io.BytesIO()
    out = io.TextIOWrapper(raw, write_through=True)
    with contextlib.redirect_stdout(out):
        api.proxy_thumb()
    return raw.getvalue().decode("latin-1").splitlines()[0]
good = "https://x.icloud-content.com/a"
print([ask(good, 200, b"\\xff\\xd8\\xff\\xe0"), ask(good, 200, b"<script>"), ask(good, 200, b"<svg>"), ask(good, 302, b""),
       ask("http://x.icloud-content.com/a", 200, b"\\xff\\xd8\\xff"), ask("https://icloud-content.com.evil.org/", 200, b"")])
""" % os.path.join(SRC, "app", "api.cgi")), str(["Content-Type: image/jpeg"] + ["Status: 502 Bad Gateway"] * 3
                                              + ["Status: 400 Bad Request"] * 2))
        cookie = self.sign_in("anna")[1]
        headers = self.request("GET", API + "?method=thumb&url=x", Cookie=cookie)[2]
        self.assertEqual(headers["Content-Security-Policy"], "default-src 'none'")

    def test_no_password_on_disk_or_in_log(self):
        # UGOS accepts anna's logout, refuses bert's and answers Chef's with garbage
        for name in ("anna", "bert", "Chef"):
            self.assertIsNone(self.sign_in(name)[0])
        for folder, _, files in os.walk(self.tmp):
            for name in files:
                with open(os.path.join(folder, name), "rb") as f:
                    content = f.read()
                for secret in (b"-geheim", b"token-anna", b"token-bert", b"token-Chef"):
                    self.assertNotIn(secret, content, name)

    def test_plain_http_refused(self):
        before = len(FakeUgos.logins)
        status, data, _ = self.request("POST", "/auth/nas", {"username": "anna", "password": "x"}, plain=True)
        self.assertEqual((status, data["error"]), (403, "https_required"))
        self.assertEqual(len(FakeUgos.logins), before)

    def test_two_factor(self):
        error, cookie, data = self.sign_in("otto")
        self.assertEqual((error, cookie), ("otp", ""))
        self.assertNotIn("pending", json.dumps(data))  # UGOS's token stays on the server
        otp = lambda ticket, code: self.request("POST", "/auth/otp", {"ticket": ticket, "code": code}, Cookie="")
        self.assertEqual(otp("made-up", "123456")[1]["error"], "otp_expired")
        self.assertEqual(otp(data["ticket"], "000000")[1]["error"], "wrong_otp")
        status, _, headers = otp(data["ticket"], "123 456")
        self.assertEqual(status, 200)
        self.assertEqual(self.env_user(headers["Set-Cookie"].split(";")[0]), "otto")
        self.assertEqual(otp(data["ticket"], "123456")[1]["error"], "otp_expired")  # used up

    def test_stops_before_ugos_locks_the_account(self):
        for _ in range(4):
            self.assertEqual(self.sign_in("bruno", "x")[0], "wrong_nas_login")
        before = len(FakeUgos.logins)
        self.assertEqual(self.sign_in("Bruno", "x")[0], "too_many")
        self.assertEqual(len(FakeUgos.logins), before)

    def test_users_stay_in_their_home(self):
        anna = self.as_user("anna")
        home, other = os.path.join(self.homes, "anna"), os.path.join(self.homes, "bert")
        top = anna("/folders", {"path": ""})["data"]["folders"]
        self.assertEqual([f["path"] for f in top], [home])
        self.assertTrue(anna("/folders", {"path": home})["success"])
        valid = lambda who, path: who(API, {"method": "config", "action": "validate_path", "path": path})["data"]["writable"]
        self.assertTrue(valid(anna, home + "/iCloud/Photos"))
        for path in (other, self.homes, home + "/../bert", home + "/zu-bert", self.nas):
            self.assertFalse(anna("/folders", {"path": path})["success"], path)
            self.assertFalse(anna("/folders", {"action": "create", "path": path, "name": "x"})["success"], path)
            self.assertFalse(valid(anna, path), path)
        # The administrator: shared folders too, but nobody else's home
        chef = self.as_user("Chef")
        top = [f["path"] for f in chef("/folders", {"path": ""})["data"]["folders"]]
        self.assertEqual(top, [os.path.join(self.homes, "Chef"), self.nas])
        self.assertTrue(valid(chef, self.nas + "/Photos"))
        self.assertFalse(valid(chef, other))
        self.assertFalse(valid(chef, self.homes))

    def test_new_account_syncs_into_home(self):
        out = self.lib(
            "import config_manager as c, sync_engine as s\n"
            "a = c.add_account('a@example.com', owner='anna')['id']\n"
            "print(c.get_sync_config(a)['target_dir'], c.get_drive_settings(a)['target_dir'])\n"
            "print(s._resolve_target_dir(%r, a))\n"
            "print(s._resolve_target_dir(%r, a))\n"
            "c.remove_account(a)" % (self.homes + "/anna/x", self.homes + "/anna/zu-bert/x"))
        home = self.homes + "/anna"
        self.assertEqual(out.splitlines(), [
            "%s/iCloud/Photos %s/iCloud/Drive" % (home, home), home + "/x",
            "__INVALID_VOLUME__:" + home + "/zu-bert/x"])

    def test_missing_home_stops_the_sync(self):
        code = "import sync_engine as s; print(s._resolve_target_dir(%r, 'alt1'))" % self.old_target
        self.assertEqual(self.lib(code), self.old_target)
        home = os.path.join(self.homes, "Chef")
        os.rename(home, home + "-weg")
        try:
            self.assertTrue(self.lib(code).startswith("__INVALID_VOLUME__:"))
        finally:
            os.rename(home + "-weg", home)

    def test_accounts_of_admin_move_to_the_nas_user(self):
        listed = lambda who: [a["id"] for a in who(API, {"method": "account", "action": "list"})["data"]["accounts"]]
        app = lambda path, form: self.request("POST", path, form)[1]  # signed in with the app password
        self.stop()
        self.start()  # a second start changes nothing
        self.assertEqual(self.env_user(self.cookie), "Chef")
        self.assertEqual(listed(app), ["alt1"])
        self.assertEqual(listed(self.as_user("Chef")), ["alt1"])
        self.assertEqual(listed(self.as_user("anna")), [])
        with open(os.path.join(self.tmp, "config", "config.json")) as f:
            self.assertEqual(list(json.load(f)["user_notifications"]), ["Chef"])

    def test_roles(self):
        for name, admin in (("anna", False), ("Chef", True)):
            data = self.as_user(name)(API, {"method": "account", "action": "list"})["data"]
            self.assertEqual(data["is_admin"], admin, name)

    def test_logout_is_per_user(self):
        _, anna, _ = self.sign_in("anna")
        _, bert, _ = self.sign_in("bert")
        self.assertEqual(self.request("POST", "/auth/logout", {}, Cookie=anna)[0], 200)
        self.assertEqual(self.request("GET", "/web/env.js", Cookie=anna)[0], 401)
        self.assertEqual(self.request("GET", "/web/env.js", Cookie=bert)[0], 200)

    def test_ugos_down(self):
        self.stop()
        good = self.env
        type(self).env = dict(good, ICS_UGOS_URL="http://127.0.0.1:9")
        try:
            self.start()
            self.assertEqual(self.sign_in("anna")[0], "ugos_unreachable")
            status = self.request("POST", "/auth/login", {"password": PASSWORD})[0]
            self.assertEqual(status, 200)
        finally:
            self.stop()
            type(self).env = good
            self.start()


if __name__ == "__main__":
    unittest.main()
