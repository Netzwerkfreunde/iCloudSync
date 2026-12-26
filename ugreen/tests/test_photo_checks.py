"""
Tests of the free space check and the completeness check of the photo sync.

A made-up iCloud account (Service, Album, photo) runs through the real sync
engine; only the download and the sign-in are replaced. Run with Python 3.12:

    python3.12 -m unittest discover -s ugreen/tests
"""

import atexit, os, sys, tempfile, types, json
import shutil, time, unittest

UGREEN = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
SRC = os.environ.get("ICS_PKG_DIR") or os.path.join(os.path.dirname(UGREEN), "spk", "icloudsync", "src")
R = os.path.join(SRC, "lib")
sys.path[:0] = [R, os.path.join(R, "vendor")]
# In memory if possible: the manifest is written once per photo
TMP = tempfile.mkdtemp(dir="/dev/shm" if os.access("/dev/shm", os.W_OK) else None)
os.environ["SYNOPKG_PKGVAR"] = os.path.join(TMP, "config")


# At the end of the run: the other test modules use the folder too
atexit.register(shutil.rmtree, TMP, ignore_errors=True)


import messages, photo_check as pc, photo_space
import config_manager as cm, sync_engine as se, sync_manifest as sm, icloud_client, notifier

GB = 1024**3
MB = 1024**2


def photo(i, size=10 * MB, name=None, live=0, zone=""):
    from pyicloud_ipd.services.photos import PhotoAsset
    import base64

    name = name or "IMG_%05d.JPG" % i
    f = {
        "filenameEnc": {"value": base64.b64encode(name.encode()).decode()},
        "itemType": {"value": "public.jpeg"},
        "resOriginalRes": {
            "value": {
                "size": size,
                "fileChecksum": "c%s%d" % (zone, i),
                "downloadURL": "https://x/%s%d?s=%d" % (zone, i, size),
            }
        },
    }
    if live:
        f["resOriginalVidComplRes"] = {
            "value": {
                "size": live,
                "fileChecksum": "v%s%d" % (zone, i),
                "downloadURL": "https://x/v%s%d?s=%d" % (zone, i, live),
            }
        }
    return PhotoAsset(
        {"recordName": "%sr%d" % (zone, i), "fields": f},
        {"recordName": "a%d" % i, "fields": {"assetDate": {"value": 1700000000000 + i * 1000}}},
    )


class Album:
    album_type = "album"
    record_name = None
    parent_folder = ""
    zone_id = None
    sequential = False

    def __init__(s, name, photos, count=None):
        s.name = name
        s.p = photos
        s.photo_count = len(photos) if count is None else count
        s.calls = 0

    def photos(s, limit=100, offset=0, direction="ASCENDING"):
        s.calls += 1
        if direction == "ASCENDING":
            return s.p[offset : offset + limit]
        return s.p[max(0, offset - limit + 1) : offset + 1][::-1]

    def refresh_urls(s, photos):
        return s.svc.batch_refresh_photo_urls(photos, zone_id=s.zone_id)


class Svc:
    def __init__(s, lib, albums=None, shared=None, shared_albums=None):
        s.full_library = lib
        s.albums = albums or {}
        s.shared_library = shared
        s.has_shared_library = shared is not None
        s.shared_library_albums = shared_albums or {}
        s.legacy_album_keys = {}
        s.legacy_shared_library_album_keys = {}
        for album in (lib, shared, *s.albums.values(), *s.shared_library_albums.values()):
            if album:
                album.svc = s

    def refresh_primary_zone(s):
        pass

    def refresh_albums(s):
        pass

    def _detect_shared_library_zone(s):
        return None


SYNC_CONFIG = cm.get_sync_config  # run() replaces it
# Looks in all accounts, and every Box is one: only on in the tests about it
CLONE_SAVED, se._clone_saved = se._clone_saved, lambda *a: False


class Box:
    n = 0

    def __init__(s, svc, **cfg):
        Box.n += 1
        s.id = "acc%05d" % Box.n
        s.dir = tempfile.mkdtemp(dir=TMP)
        s.svc = svc
        s.notes = []
        s.free = 100 * GB
        s.fail = set()
        s.bad = set()
        c = cm.load_config()
        c.setdefault("accounts", []).append(
            {"id": s.id, "apple_id": "a@example.com", "status": "authenticated"}
        )
        cm.save_config(c)
        sc = SYNC_CONFIG(s.id)
        sc["target_dir"] = s.dir
        sc["conflict"] = "skip"
        sel = cfg.pop("selected", None)
        if sel is not None:
            sc["albums"]["selected"] = sel
        sc.update(cfg)
        s.cfg = sc
        s.immich = None
        s.onfile = None

    def run(s):
        s.get = 0
        se._resolve_target_dir = lambda p, a=None: p
        cm.get_sync_config = lambda a: json.loads(json.dumps(s.cfg))
        icloud_client.get_client = lambda *a: types.SimpleNamespace(
            restore_session=lambda: True,
            transient_error=False,
            api=types.SimpleNamespace(photos=s.svc, session=None),
        )

        s.dates = {}  # file name -> date the download was asked to set

        def dl(url, dest, root, session=None, mtime=None):
            s.dates[os.path.basename(dest)] = mtime
            if s.onfile:
                s.onfile(url)
            if url.split("?")[0] in s.fail:
                return False
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            if os.path.lexists(dest):
                os.remove(dest)  # replaced like in the real download, links keep the old file
            with open(dest, "wb") as f:
                f.truncate(int(url.split("s=")[1]))
            s.get += 1
            return True

        se._download_file = dl
        notifier.notify = lambda a, k, *x, **y: s.notes.append((k, y.get("args")))
        real = os.statvfs
        os.statvfs = lambda p: types.SimpleNamespace(f_bavail=s.free // 4096, f_frsize=4096)
        try:
            return se.run_sync(s.id)
        finally:
            os.statvfs = real


def lib(n, **k):
    return [photo(i, **k) for i in range(n)]


class SpaceTest(unittest.TestCase):
    def during(s, b):
        seen = []
        b.onfile = lambda u: seen.append(list(se.SyncProgress.load(b.id).warnings))
        p = b.run()
        return p, (seen[0] if seen else None)

    def test_first_run_low_space(s):
        b = Box(Svc(Album("All Photos", lib(600))))
        b.free = 5 * GB
        p, w = s.during(b)
        s.assertEqual(p.status, "complete")
        s.assertEqual(len(w), 1)
        k, a = messages.classify(w[0])
        s.assertEqual((k, a), ("photo_space", ["5.9 GB", "5.0 GB"]))
        s.assertEqual(b.notes[0][0], "photo_space")
        s.assertEqual(p.warnings, [])
        s.assertEqual(p.synced_photos, 600)
        b.notes.clear()
        b.free = 0
        p = b.run()
        s.assertEqual((p.warnings, b.notes), ([], []))

    def test_enough(s):
        b = Box(Svc(Album("All Photos", lib(600))))
        p, w = s.during(b)
        s.assertEqual((w, b.notes), ([], []))

    def test_album_in_library(s):
        l = lib(300)
        b = Box(Svc(Album("All Photos", l), {"A": Album("A", l)}), selected={"All Photos": True, "A": True})
        b.free = int(4.5 * GB)
        p, w = s.during(b)
        s.assertEqual(w, [])
        b = Box(Svc(Album("All Photos", l), {"A": Album("A", l)}), selected={"All Photos": False, "A": True})
        b.free = 3 * GB
        p, w = s.during(b)
        s.assertEqual(len(w), 1)

    def test_live_and_shared(s):
        sh = [photo(i, zone="s", live=10 * MB) for i in range(300)]
        b = Box(
            Svc(Album("All Photos", lib(300)), shared=Album("All Photos", sh, count=310)), live_photos=True
        )
        b.free = 9 * GB
        p, w = s.during(b)
        s.assertEqual(messages.classify(w[0])[1][0], "9.0 GB")
        s.assertEqual(p.synced_photos, 600)
        b.free = 0
        p = b.run()
        s.assertEqual(p.warnings, [])  # 10 phantom entries stay quiet

    def test_name_taken_quiet(s):
        b = Box(Svc(Album("All Photos", lib(50))))
        b.run()
        sm.clear_all(b.id)
        os.remove(photo_space._state_path(b.id))
        b.run()
        b.free = 0
        b.notes.clear()
        p = b.run()
        s.assertEqual((p.warnings, b.notes), ([], []))

    def test_new_after_known(s):
        l = lib(600)
        a = Album("All Photos", l)
        b = Box(Svc(a))
        b.run()
        a.p = l + [photo(i) for i in range(600, 700)]
        a.photo_count = 700
        a.calls = 0
        b.free = GB + 500 * MB
        p, w = s.during(b)
        s.assertEqual(messages.classify(w[0])[1][0], "1000 MB")

    def test_both(s):
        b = Box(Svc(Album("All Photos", [photo(i, name="I%d.HEIC" % i) for i in range(100)])), formats="both")
        b.free = 2 * GB
        p, w = s.during(b)
        s.assertEqual(messages.classify(w[0])[1][0], "2.0 GB")

    def test_failed_estimate(s):
        a = Album("All Photos", lib(20))
        b = Box(Svc(a))
        o = photo_space._sample_average
        photo_space._sample_average = lambda *x: 1 / 0
        try:
            p = b.run()
        finally:
            photo_space._sample_average = o
        s.assertEqual((p.status, p.synced_photos), ("complete", 20))

    def test_immich_no_local(s):
        plan = [("A", "albums", "", 100, 0), ("B", "albums", "", 100, 0)]
        v = Svc(None, {"A": Album("A", lib(100)), "B": Album("B", lib(100))})
        b = Box(v)
        f = lambda k: photo_space.estimate(b.id, v, plan, {}, b.dir, "Shared", k)
        s.assertEqual((f(True), f(False)), (2000 * MB, 1000 * MB))


keys = lambda p: [messages.classify(w) for w in p.warnings]


class CompletenessTest(unittest.TestCase):
    def test_complete(s):
        l = lib(300)
        b = Box(
            Svc(Album("All Photos", l), {"A": Album("A", l[:50])}), selected={"All Photos": True, "A": True}
        )
        s.assertEqual(b.run().warnings, [])
        s.assertEqual(b.run().warnings, [])

    def test_failed(s):
        b = Box(Svc(Album("All Photos", lib(30))))
        b.fail = {"https://x/3", "https://x/4"}
        s.assertEqual(keys(b.run()), [("photos_missing", ["2", "30", "All Photos"])])
        b.fail = set()
        s.assertEqual(b.run().warnings, [])

    def test_stale_rows_do_not_hide(s):
        l = lib(30)
        a = Album("All Photos", l)
        b = Box(Svc(a))
        b.run()
        a.p = l[10:] + [photo(i) for i in range(30, 40)]
        b.fail = {"https://x/35"}
        s.assertEqual(keys(b.run()), [("photos_missing", ["1", "30", "All Photos"])])

    def test_shared_count_too_high(s):
        b = Box(
            Svc(
                Album("All Photos", lib(10)),
                shared=Album("All Photos", [photo(i, zone="s") for i in range(500)], count=515),
            )
        )
        s.assertEqual(b.run().warnings, [])

    def test_list_short(s):
        b = Box(
            Svc(
                Album("All Photos", lib(10)),
                shared=Album("All Photos", [photo(i, zone="s") for i in range(400)], count=900),
            )
        )
        s.assertEqual(keys(b.run()), [("photos_list_short", ["900", "Shared Library", "400"])])

    def test_count_too_low(s):
        b = Box(Svc(Album("All Photos", lib(300), count=49)))
        s.assertEqual(b.run().warnings, [])

    def test_stopped(s):
        b = Box(Svc(Album("All Photos", lib(300))))
        b.onfile = lambda u: se.request_stop(b.id)
        p = b.run()
        s.assertEqual((p.status, p.warnings), ("stopped", []))

    def test_names(s):
        b = Box(Svc(Album("All Photos", lib(20))))
        b.run()
        sm.clear_all(b.id)
        s.assertEqual(b.run().warnings, [])
        f = [os.path.join(d, x) for d, _, fs in os.walk(b.dir) for x in fs if x == "IMG_00002.JPG"][0]
        open(f, "w").write("other")
        s.assertEqual(keys(b.run())[0][0], "photos_name_taken")
        s.assertEqual(open(f).read(), "other")

    def test_files(s):
        l = lib(20, live=MB)
        b = Box(
            Svc(Album("All Photos", l), {"A": Album("A", l)}),
            selected={"All Photos": True, "A": True},
            live_photos=True,
        )
        b.run()
        r = pc.check_files(b.id)
        s.assertEqual(
            [r[k] for k in ("status", "checked", "missing", "empty", "size")], ["done", 80, 0, 0, 0]
        )
        by = {}
        for x in sm.all_rows(b.id):
            if x["album"] == "All Photos":
                by[x["filename"]] = x["local_path"]
        os.remove(by["IMG_00001.JPG"])
        os.truncate(by["IMG_00002.JPG"], 0)
        os.truncate(by["IMG_00003.JPG"], 99)
        r = pc.check_files(b.id)
        s.assertEqual([r[k] for k in ("missing", "empty", "size")], [1, 2, 2])  # album links share the file
        b.run()
        s.assertEqual(pc.check_files(b.id)["missing"], 0)

    def test_converted(s):
        b = Box(Svc(Album("All Photos", lib(3))))
        b.run()
        x = sm.all_rows(b.id)[0]
        j = x["local_path"][:-4] + "x.jpg"
        open(j, "w").write("jpg")
        for al in ("All Photos", "A"):
            sm.mark_synced(b.id, "h", al, "X.HEIC" if al != "A" else "X.jpg", j, size=5 * MB)
        s.assertEqual(pc.check_files(b.id)["size"], 0)

    def test_immich_gone(s):
        b = Box(Svc(Album("All Photos", lib(3))))
        b.run()
        for x in sm.all_rows(b.id):
            os.remove(x["local_path"])
            sm.immich_mark(
                b.id,
                x["record_id"],
                "uploaded",
                asset_id="i" + x["record_id"],
                icloud_checksum=x["record_id"].replace("r", "c"),
            )
        old = cm.get_immich_settings
        o = {"mode": "upload", "keep_local_copy": False}
        try:
            cm.get_immich_settings = lambda a: o
            s.assertEqual(pc.check_files(b.id)["missing"], 0)
            o["keep_local_copy"] = True
            s.assertEqual(pc.check_files(b.id)["missing"], 3)
        finally:
            cm.get_immich_settings = old

    def test_handler_process(s):
        b = Box(Svc(Album("All Photos", lib(5))))
        b.run()
        os.makedirs(os.path.join(cm.PKG_VAR, "logs"), exist_ok=True)
        from handlers import check

        P = lambda **k: types.SimpleNamespace(getvalue=lambda n, d=None: dict(k, account_id=b.id).get(n, d))
        s.assertEqual(check.handle(P(action="status"))["data"]["status"], "never")
        s.assertEqual(check.handle(P(action="start"))["data"]["status"], "running")
        for _ in range(100):
            r = check.handle(P(action="status"))["data"]
            if r["status"] != "running":
                break
            time.sleep(0.1)
        s.assertEqual((r["status"], r["checked"]), ("done", 5))
        with se._account_lock(b.id):
            q = se.SyncProgress(b.id)
            q.status = "syncing"
            q.save()
            s.assertFalse(check.handle(P(action="start"))["success"])
        pc._save(b.id, {"status": "running", "started_at": 1})
        s.assertEqual(pc.load(b.id)["status"], "error")


def path_of(box, name):
    return [os.path.join(d, x) for d, _, names in os.walk(box.dir) for x in names if x == name][0]


class ReviewTest(unittest.TestCase):
    """Cases in which a check could stay silent or give wrong advice."""

    def conflict(self, existing, **kw):
        """A photo whose place in the target folder is taken by `existing`."""
        album = Album("All Photos", [photo(1, name="A.JPG", **kw)])
        b = Box(Svc(album), live_photos=True)
        b.run()
        os.rename(path_of(b, "A.JPG"), os.path.join(os.path.dirname(path_of(b, "A.JPG")), existing))
        for name in ("A.MOV",) if existing != "A.MOV" and kw.get("live") else ():
            os.remove(path_of(b, name))
        sm.clear_all(b.id)
        return b, [k for k, _ in keys(b.run())]

    def test_case_variant(self):
        self.assertEqual(self.conflict("a.jpg")[1], [])  # same size: the photo itself
        b, _ = self.conflict("a.jpg")
        os.truncate(path_of(b, "a.jpg"), 7)
        self.assertEqual([k for k, _ in keys(b.run())], ["photos_name_taken"])

    def test_only_the_video_is_there(self):
        self.assertEqual(self.conflict("A.MOV", live=MB)[1], ["photos_name_taken"])

    def test_list_ends_early(self):
        class Short(Album):
            def photos(s, limit=100, offset=0, direction="ASCENDING"):
                return (
                    super().photos(min(limit, max(0, 300 - offset)), offset, direction)
                    if offset < 300
                    else []
                )

        full = lib(900)
        b = Box(Svc(Short("All Photos", full)))
        self.assertEqual(keys(b.run()), [("photos_list_short", ["900", "All Photos", "300"])])
        b.svc.full_library = Album("All Photos", full)
        b.free = 2 * GB
        b.run()
        self.assertEqual([k for k, _ in b.notes], ["photo_space"])

    def test_deleted_in_icloud_do_not_hide_new_ones(self):
        a = Album("All Photos", lib(600))
        b = Box(Svc(a))
        b.run()
        a.p = a.p[400:]
        a.photo_count = 200
        b.run()
        a.p = a.p + [photo(i) for i in range(1000, 1300)]
        a.photo_count = 500
        b.free = 2 * GB
        b.run()
        self.assertEqual(b.notes[0][1][1], "2.9 GB")
        sm.clear_all(b.id)  # never more than the library has
        self.assertLessEqual(
            photo_space.estimate(
                b.id, b.svc, [("All Photos", "photostream", "", 500, 0)], {}, b.dir, "Shared"
            ),
            5000 * MB,
        )

    def test_file_gone_here_and_in_icloud(self):
        a = Album("All Photos", lib(20, live=MB))
        b = Box(Svc(a), live_photos=True)
        b.run()
        a.p = a.p[1:]
        a.photo_count = 19
        b.run()
        for name in ("IMG_00000.JPG", "IMG_00000.MOV", "IMG_00005.JPG"):
            os.remove(path_of(b, name))
        r = pc.check_files(b.id)
        self.assertEqual((r["missing"], r["gone"]), (1, 2))

    def test_sequential_list(self):
        class Sequential(Album):
            sequential = True

            def photos(s, limit=100, offset=0, direction="ASCENDING"):
                assert direction == "ASCENDING" and offset in (0, getattr(s, "at", 0)), offset
                s.at = offset + limit
                return super().photos(limit, offset, direction)

        shared = Sequential("All Photos", [photo(i, zone="s") for i in range(1200)])
        b = Box(Svc(Album("All Photos", []), shared=shared))
        b.free = 5 * GB
        p = b.run()
        self.assertEqual((p.synced_photos, p.warnings), (1200, []))
        self.assertEqual(b.notes[0][1][1], "11.7 GB")

    def test_texts(self):
        old = notifier._dsm_language
        try:
            for lang in ("enu", "ger", "chs", "nld"):
                notifier._dsm_language = lambda: lang
                title, text = notifier.render("photo_space_title", "photo_space_msg", ["a@b", "2 GB", "1 GB"])
                self.assertNotIn("photo_space", title + text)
                for part in ("a@b", "2 GB", "1 GB"):
                    self.assertIn(part, text)
        finally:
            notifier._dsm_language = old


if __name__ == "__main__":
    unittest.main()
