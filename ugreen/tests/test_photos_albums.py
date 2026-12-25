"""
Tests of the albums in UGREEN Photos: the root process (photos_albums.py), its
socket and the call after a sync. UGREEN's tool is played by a script that
answers like the one of UGREEN Photos 2.7.
"""
import json, os, stat, sys, tempfile, threading, unittest
from unittest import mock

import test_photo_checks as base
from test_photo_checks import cm
import photos_app

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.realpath(__file__))))
import photos_albums as pa

TOOL = r'''#!%s
import json, os, sys
file = %r
a = sys.argv[1:]
db = json.load(open(file))
db["calls"].append(a)
opt = lambda n, d=None: a[a.index(n) + 1] if n in a else d
cmd = next(x for x in a if x.startswith("+"))
def out(data, ok=True):
    json.dump(db, open(file, "w"))
    print(json.dumps({"ok": True, "data": data} if ok else {"ok": False, "error": {"message": data}}))
    sys.exit()
if cmd == db.get("fail"):
    out("broken", False)
if cmd == "+folder-info":
    import csv
    paths = [p for i, x in enumerate(a) if x == "--path" for p in next(csv.reader([a[i + 1]]))]
    out({"folders": [{"path": p} for p in paths if p in db["known"]]})
if cmd == "+albums":
    page, size = int(opt("--page")), int(opt("--page-size"))
    items = [{"album_uuid": str(i), "album_name": x["name"], "album_type": x["type"]} for i, x in enumerate(db["albums"])]
    items = items[(page - 1) * size:page * size]
    out({"count": len(items), "items": items} if items else {"count": 0})
if cmd == "+album":
    x = db["albums"][int(opt("--album-uuid"))]
    out({"dir_range": [{"dir": d, "storage_type": 3} for d in x["dirs"]]})
if cmd == "+create-album":
    r = json.loads(opt("--request-json"))
    d, = r["dirRange"]
    assert set(d) == {"dir", "storage_type", "status", "folder_type"} and r["albumType"] == "ALBUM_TYPE_CONDITION"
    db["albums"].append({"name": r["albumName"], "type": 2, "dirs": [d["dir"]], "folder_type": d["folder_type"], "uid": opt("--uid")})
    out({"album_uuid": str(len(db["albums"]) - 1)})
'''


class Base(unittest.TestCase):
    def setUp(s):
        tmp = tempfile.TemporaryDirectory()
        s.addCleanup(tmp.cleanup)
        s.tmp = os.path.realpath(tmp.name)
        # The real rule wants /volume…; the test folder takes its place
        s.homes = s.tmp + "/volume1/@home"
        s.albums = s.homes + "/anna/iCloud/Photos/Albums"
        for name in ("Rome", "Köln, Bonn & \"mehr\"", "Trips/Rome"):
            os.makedirs(os.path.join(s.albums, name))
        os.makedirs(s.homes + "/bert/Photos")
        os.makedirs(s.tmp + "/volume1/iCloud/Albums/Rome")
        s.db, tool = s.tmp + "/db.json", s.tmp + "/tool"
        with open(tool, "w") as f:
            f.write(TOOL % (sys.executable, s.db))
        os.chmod(tool, 0o755)
        s.write(calls=[], known=[], albums=[])
        s.owners = {"anna": 1001, "bert": 1002}
        real = os.stat
        def fake_stat(p, *a, **k):  # owners without being root
            r = real(p, *a, **k)
            uid = s.owners.get(os.path.basename(str(p)))
            return os.stat_result((r[0], r[1], r[2], r[3], uid) + tuple(r)[5:10]) if uid is not None else r
        locate = pa.locate
        def inside(path, *a):
            if isinstance(path, str) and path.startswith(s.tmp + "/"):
                with mock.patch.object(pa.re, "match", lambda p, t: __import__("re").compile(p.replace("/volume", s.tmp + "/volume")).match(t)):
                    return locate(path, *a)
            return locate(path, *a)
        for target, name, value in ((pa, "TOOL", tool), (pa, "register", lambda uid: None), (pa, "locate", inside),
                                    (pa.os, "stat", fake_stat)):
            p = mock.patch.object(target, name, value)
            p.start()
            s.addCleanup(p.stop)

    def write(s, **kw):
        db = json.load(open(s.db)) if os.path.exists(s.db) else {}
        with open(s.db, "w") as f:
            json.dump(dict(db, **kw), f)

    def read(s, key):
        with open(s.db) as f:
            return json.load(f)[key]

    def ask(s, *names, user="anna", homes=None, root=None):
        return pa.create_albums({"user": user, "albums": [
            {"name": os.path.basename(n), "path": os.path.join(root or s.albums, n)} for n in names]},
            s.homes if homes is None else homes, 1000)

    P = "/home/anna/iCloud/Photos/Albums/"


class ServiceTest(Base):
    def test_create_once(s):
        name = 'Köln, Bonn & "mehr"'
        s.write(known=[s.P + "Rome", s.P + name])
        r = s.ask("Rome", name)
        s.assertEqual((len(r["created"]), r.get("error")), (2, None))
        s.assertEqual([(a["name"], a["dirs"], a["folder_type"], a["uid"]) for a in s.read("albums")],
                      [("Rome", [s.P + "Rome"], 2, "1001"), (name, [s.P + name], 2, "1001")])
        s.assertEqual(len(s.ask("Rome", name)["existing"]), 2)
        s.assertEqual(len(s.read("albums")), 2)

    def test_not_created(s):
        """Unknown to Photos; name taken, by an old album and within one run."""
        s.write(known=[s.P + "Rome", s.P + "Trips/Rome"])
        r = s.ask("Rome", "Trips/Rome", 'Köln, Bonn & "mehr"')
        s.assertEqual([len(r[k]) for k in ("created", "taken", "unknown")], [1, 1, 1])
        s.write(albums=[{"name": "rome ", "type": 1, "dirs": []}])
        s.assertEqual(len(s.ask("Rome")["taken"]), 1)

    def test_existing_album_on_a_later_page(s):
        s.write(known=[s.P + "Rome"], albums=[{"name": "n%d" % i, "type": 1} for i in range(5)]
                + [{"name": "Renamed", "type": 2, "dirs": [s.P + "Rome"]}])
        with mock.patch.object(pa, "PAGE", 2):
            s.assertEqual(len(s.ask("Rome")["existing"]), 1)

    def test_error_creates_nothing(s):
        s.write(known=[s.P + "Rome"], albums=[{"name": "x", "type": 2, "dirs": ["/y"]}])
        for step in ("+folder-info", "+albums", "+album", "+create-album"):
            s.write(fail=step)
            r = s.ask("Rome")
            s.assertIn("broken", r["error"])
            s.assertEqual((r["created"], len(s.read("albums"))), ([], 1))

    def test_only_the_own_folders(s):
        os.symlink(s.homes + "/bert/Photos", s.albums + "/link")
        s.write(known=["/home/bert/Photos"])
        for path in (s.homes + "/bert/Photos", s.albums + "/link", s.albums + "/../../../../bert/Photos",
                     "/etc", "/volume1/gone", s.albums + "/Rome\n"):
            s.assertEqual(len(s.ask(path)["unknown"]), 1, path)
        s.assertEqual(s.read("calls"), [])

    def test_only_a_subfolder_mounted(s):
        """Docker creates the folders above the mount as root."""
        s.write(known=[s.P + "Rome"])
        s.owners["anna"] = 0
        s.assertEqual(len(s.ask("Rome")["unknown"]), 1)
        s.assertEqual(len(s.ask("Rome", homes="")["created"]), 1)
        s.assertEqual(s.read("albums")[0]["uid"], "1000")

    def test_shared_folder(s):
        shared = s.tmp + "/volume1/iCloud/Albums"
        s.write(known=[shared + "/Rome"])
        s.assertEqual(len(s.ask("Rome", root=shared, user="admin", homes="")["created"]), 1)
        a, = s.read("albums")
        s.assertEqual((a["uid"], a["folder_type"], a["dirs"]), ("1000", 1, [shared + "/Rome"]))


class SyncTest(Base):
    def setUp(s):
        super().setUp()
        sock = s.tmp + "/run/albums.sock"
        for target, name, value in ((pa, "SOCKET", sock), (photos_app, "SOCKET", sock),
                                    (cm, "get_account", lambda i: {"owner": "anna"}),
                                    (cm, "get_account_dir", lambda i: s.tmp)):
            p = mock.patch.object(target, name, value)
            p.start()
            s.addCleanup(p.stop)
        s.server = pa.Server(os.getuid(), os.getgid(), s.homes)
        threading.Thread(target=s.server.serve_forever, daemon=True).start()
        s.addCleanup(s.server.server_close)
        s.addCleanup(s.server.shutdown)
        s.plan = [("All Photos", "albums", "", 1, 0), ("Rome", "albums", "Rome", 1, 0), ("Gone", "albums", "Gone", 1, 0),
                  ("All Photos", "shared_library", "", 1, 0)]
        s.write(known=[s.P + "Rome"])

    def sync(s):
        photos_app.after_sync("x", s.plan, os.path.dirname(s.albums))
        return photos_app.load("x")

    def test_after_sync(s):
        s.sync()
        s.assertEqual(s.read("calls"), [])  # off by default
        photos_app.set_enabled("x", True)
        s.assertEqual(s.sync()["state"]["created"], 1)
        s.assertEqual([a["name"] for a in s.read("albums")], ["Rome"])
        s.write(albums=[], calls=[])  # deleted by the user: it stays deleted
        s.sync()
        s.assertEqual((s.read("albums"), s.read("calls")), ([], []))
        photos_app.set_enabled("x", False)
        photos_app.set_enabled("x", True)
        s.assertEqual(s.sync()["state"]["created"], 1)

    def test_waits_for_photos(s):
        photos_app.set_enabled("x", True)
        s.write(known=[])
        s.assertEqual(s.sync()["state"]["waiting"], ["Rome"])
        s.write(known=[s.P + "Rome"])
        s.assertEqual(s.sync()["state"]["created"], 1)

    def test_socket(s):
        s.assertEqual(stat.S_IMODE(os.lstat(pa.SOCKET).st_mode), 0o600)
        photos_app.set_enabled("x", True)
        s.server.client_uid += 1  # somebody else
        s.assertIn("failed", s.sync()["state"]["error"])
        os.unlink(pa.SOCKET)
        s.assertFalse(photos_app.available())
        s.assertIn("failed", s.sync()["state"]["error"])
        s.assertEqual(s.read("calls"), [])


if __name__ == "__main__":
    unittest.main()
