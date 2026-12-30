"""
Tests of the albums in the Albums tab and in the sync: names with spaces at
the ends, albums Apple does not list, photos of the Shared Library in personal
albums (Apple's answers are made up in the form a real account gave them).
"""

import base64, hashlib, json, os, types, unittest
from unittest import mock

import test_photo_checks as base
from test_photo_checks import Album, Box, Svc, cm, photo, se
import album_relations as ar, handlers.album as ha, handlers.config as hc, messages, photo_space
from pyicloud_ipd.services import photos as ps


def files(b):
    return sorted(os.path.relpath(os.path.join(d, n), b.dir) for d, _, names in os.walk(b.dir) for n in names)


class NamesTest(unittest.TestCase):
    def box(s, albums, selected):
        """A Box whose settings are really stored."""
        b = Box(Svc(Album("All Photos", []), {n: Album(n.rsplit("/", 1)[-1], p) for n, p in albums.items()}))
        for a in b.svc.albums.values():
            a.album_type = "user"
        cm.get_sync_config = base.SYNC_CONFIG
        config = cm.get_sync_config(b.id)
        config.update(target_dir=b.dir, conflict="skip")
        config["albums"]["selected"] = dict({"All Photos": False}, **selected)
        cm.save_sync_config(b.id, config)
        return b

    def run_box(s, b):
        b.cfg = base.SYNC_CONFIG(b.id)
        try:
            return b.run()
        finally:
            cm.get_sync_config = base.SYNC_CONFIG

    def selected(s, b, section="albums"):
        return {k: v for k, v in base.SYNC_CONFIG(b.id)[section]["selected"].items() if k != "All Photos"}

    def call(s, b, **kw):
        params = types.SimpleNamespace(getvalue=lambda k, d="": dict(kw, account_id=b.id).get(k, d))
        with mock.patch.object(ha, "_get_authenticated_client", lambda p: (
                types.SimpleNamespace(api=types.SimpleNamespace(photos=b.svc)), None)):
            return (hc if kw["action"] == "set_album" else ha).handle(params)

    def test_space_at_the_end(s):
        """Tick, count, preview and sync of an album called "RAW "."""
        b = s.box({"RAW ": [photo(1, 9)]}, {})
        b.svc.shared_albums = {}
        s.assertTrue(s.call(b, action="set_album", album="RAW ", enabled="true")["success"])
        s.assertEqual(s.selected(b), {"RAW ": True})
        s.assertEqual(s.call(b, action="count", album="RAW ")["data"]["photo_count"], 1)
        s.assertEqual(len(s.call(b, action="photos", album="RAW ")["data"]["photos"]), 1)
        p = s.run_box(b)
        s.assertEqual((p.status, p.warnings, len(files(b))), ("complete", [], 1))
        s.assertIn("/RAW/", "/" + files(b)[0])  # the folder without the space
        s.assertFalse(s.call(b, action="set_album", album="  ", enabled="true")["success"])

    def test_stored_without_the_space(s):
        """Ticks older versions stored are moved if it is clear to what."""
        b = s.box({"RAW ": [photo(1, 9)], "Two ": [], " Two": [], "Off ": [photo(2, 9)]},
                  {"RAW": True, "Two": True, "Off": False})
        p = s.run_box(b)
        s.assertEqual(s.selected(b), {"RAW ": True, "Two": True, "Off": False})
        s.assertEqual((len(files(b)), p.warnings), (1, ["Album(s) not found in iCloud: Two"]))

    def test_missing_album_keeps_its_tick(s):
        b = s.box({"A": [photo(1, 9)]}, {"A": True, "Gone": True})
        p = s.run_box(b)
        s.assertEqual((p.status, len(files(b))), ("complete", 1))
        s.assertEqual(messages.classify(p.warnings[0]), ("album_gone", ["Gone"]))
        s.assertEqual(s.selected(b), {"A": True, "Gone": True})

    def test_unreadable_list_keeps_all_ticks(s):
        """Older versions unticked every album after one failed request."""
        b = s.box({}, {"A": True, "B": True})
        b.svc.legacy_album_keys = None
        p = s.run_box(b)
        s.assertEqual([messages.classify(w) for w in p.warnings], [("album_list_unreadable", ["2"])])
        s.assertEqual(s.selected(b), {"A": True, "B": True})

    def test_missing_album_can_be_unticked(s):
        b = s.box({"A": []}, {"Gone": True})
        b.svc.shared_albums = {}
        names = lambda action: [a["key"] for a in s.call(b, action=action)["data"]["albums"]]
        s.assertEqual((names("list"), names("cached")), (["A", "Gone"], ["A", "Gone"]))
        s.call(b, action="set_album", album="Gone", enabled="false")
        s.assertEqual((names("list"), names("cached")), (["A"], ["A"]))


class Library:
    """The session of a PhotosService: a main and a Shared Library.

    primary, shared: {photo number: album names}; every photo is asset a<n>
    with master r<n>."""

    def __init__(s, primary, shared, private_db=True):
        s.primary, s.shared, s.private_db = primary, shared, private_db
        s.log = []  # (rn, active) of the relations, a sync token is a position in it
        s.page, s.changes, s.lookups = 3, 0, []
        s.break_at = s.break_lookup = None
        s.expired = set()
        s.hidden, s.trash = set(), set()
        s.both = set()  # photos of the Shared Library the main library counts and lists too
        s.uncounted = 0  # Apple counts that many more than it lists
        s.moved, s.lost = set(), set()  # records of the main library that are not listed: empty ones, photos
        for photos in (primary, shared):
            for n, names in (photos or {}).items():
                s.log += [("a%d-IN-%s" % (n, a), True) for a in names]

    def post(s, url, params=None, data=None, headers=None):
        d = s.answer(url, json.loads(data))
        return types.SimpleNamespace(json=lambda: d, status_code=200)

    def request(s, method, url, **k):
        return s.post(url, data=k["data"])

    def records(s, n):
        p = photo(n, 10 + n)
        a = dict(p._asset, recordName="a%d" % n, recordType="CPLAsset")
        a["fields"] = dict(a["fields"], masterRef={"value": {"recordName": p.id}}, assetDate={"value": 1000 + n},
                           isDeleted={"value": int(n in s.trash)}, isHidden={"value": int(n in s.hidden)})
        return dict(p._master, recordType="CPLMaster"), a

    def answer(s, url, q):
        if url.endswith("zones/list"):
            return {"zones": [{"zoneID": {"zoneName": z}} for z in ["PrimarySync"] * ("/private/" in url)
                              + ["SharedSync-1"] * (s.shared is not None and s.private_db == ("/private/" in url))]}
        if url.endswith("changes/zone"):
            zone = q["zones"][0]
            assert zone["zoneID"]["zoneName"] == "PrimarySync"
            s.changes += 1
            start = zone.get("syncToken")
            if start in s.expired:
                return {"zones": [{"serverErrorCode": "BAD_REQUEST", "reason": "Unknown sync continuation type"}]}
            start = int(start or 0)
            if s.break_at is not None and start >= s.break_at:
                return {"zones": [{"serverErrorCode": "TRY_AGAIN_LATER"}]}
            end = min(len(s.log), start + s.page)
            return {"zones": [{"syncToken": str(end), "moreComing": end < len(s.log), "records": [
                {"recordName": rn, "recordType": "CPLContainerRelation", "fields": {}} if on
                else {"recordName": rn, "deleted": True} for rn, on in s.log[start:end]]}]}
        if url.endswith("batch"):
            album = q["batch"][0]["query"]["filterBy"]["fieldValue"]["value"][0].split(":")[-1]
            return {"batch": [{"records": [{"fields": {"itemCount": {"value": len(s.of(album)) + s.uncounted}}}]}]}
        zone = q["zoneID"]["zoneName"]
        if url.endswith("lookup"):
            names = [r["recordName"] for r in q["records"]]
            s.lookups.append((zone, len(names)))
            assert zone != "SharedSync-1" or s.private_db == ("/private/" in url)
            if s.break_lookup:
                return {"records": [{"recordName": n, "serverErrorCode": "TRY_AGAIN_LATER"} for n in names]}
            found = {r["recordName"]: r for n in (s.shared if zone == "SharedSync-1" else [*s.primary, *s.lost])
                     for r in s.records(n)}
            if zone != "SharedSync-1":
                found.update({"a%d" % n: {"recordName": "a%d" % n, "recordType": "CPLAsset", "fields": {
                    "isSparsePrivateRecord": {"value": 1}}} for n in s.moved})
            return {"records": [found.get(n, {"recordName": n, "serverErrorCode": "NOT_FOUND"}) for n in names]}
        if q["query"]["recordType"] == "CPLAlbumByPositionLive":
            names = sorted({rn.split("-IN-")[1] for rn, _ in s.log}) if not q["query"].get("filterBy") else []
            return {"records": [{"recordName": a, "fields": {"albumName": {"value": a}}} for a in names]}
        f = {x["fieldName"]: x["fieldValue"]["value"] for x in q["query"]["filterBy"]}
        got, at = s.of(f["parentId"]), f["startRank"]
        got = got[at:at + 2] if f["direction"] == "ASCENDING" else got[max(0, at - 1):at + 1][::-1]
        return {"records": [r for n in got for r in s.records(n)]}

    def of(s, album):
        return [n for n, names in sorted(s.primary.items()) if album in names] + [
            n for n in sorted(s.both) if album in s.shared[n]]


class LibrarySvc(ps.PhotosService):
    def __init__(s, session):
        super().__init__("https://ck", session, {"dsid": "42"}, shared_streams_url=None)

    full_library = None


class SameNamesTest(unittest.TestCase):
    """The setting for conflicts is "skip" in all of these."""

    def test_other_photo_of_an_earlier_run(s):
        lib = [photo(1, 9, name="A.JPG")]
        b = Box(Svc(Album("All Photos", lib), {"X": Album("X", lib[:])}), selected={"X": True})
        b.run()
        lib.append(photo(2, 8, name="A.JPG"))
        lib.append(photo(3, 7, name="a.jpg"))
        b.svc.albums["X"].p.extend(lib[1:])
        p = b.run()
        s.assertEqual((p.warnings, p.failed_photos), ([], 0))
        names = [f.rsplit("/", 1)[1] for f in files(b)]
        s.assertEqual(sorted(names), sorted(["A.JPG", "A_1.JPG", "a_2.jpg"] * 2))
        before = files(b)
        s.assertEqual((b.run().warnings, b.get, files(b)), ([], 0, before))

    def test_foreign_file_is_still_skipped(s):
        b = Box(Svc(Album("All Photos", [photo(1, 9, name="A.JPG")])))
        b.run()
        path = os.path.join(b.dir, files(b)[0])
        b.svc.full_library.p.append(photo(2, 8, name="B.JPG"))
        with open(os.path.join(os.path.dirname(path), "B.JPG"), "w") as f:
            f.write("of the user")
        p = b.run()
        s.assertEqual([messages.classify(w)[0] for w in p.warnings], ["photos_name_taken"])
        s.assertEqual(len(files(b)), 2)


class SameContentTest(unittest.TestCase):
    """Name taken: Apple's checksum tells whether the file is the same photo."""

    def real(s, p):
        """With the checksum of the zeros the made-up download writes."""
        for key in ("resOriginalRes", "resOriginalVidComplRes"):
            v = p._master["fields"].get(key, {}).get("value")
            if v:
                v["fileChecksum"] = base64.b64encode(b"\1" + hashlib.sha1(
                    b"com.apple.XattrObjectSalt\0com.apple.DataObjectSalt\0" + bytes(v["size"])).digest()).decode()
        return type(p)(p._master, p._asset)  # it keeps the values it was made with

    def box(s, *photos, **cfg):
        return Box(Svc(Album("All Photos", [s.real(p) for p in photos])), **cfg)

    def put(s, b, name, data):
        """A file of the user where the sync saves photos."""
        other = Box(Svc(Album("All Photos", [photo(1, 9, name="A.JPG")])))
        other.run()
        path = os.path.join(b.dir, os.path.dirname(files(other)[0]), name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(data)
        return path

    def names(s, b):
        return [os.path.basename(f) for f in files(b)]

    def test_file_of_the_user_is_taken_over(s):
        for conflict in ("skip", "overwrite", "rename"):
            b = s.box(photo(1, 9, name="A.JPG"), conflict=conflict)
            inode = os.stat(s.put(b, "A.JPG", bytes(9))).st_ino
            p = b.run()
            s.assertEqual((b.get, p.warnings, p.synced_photos, s.names(b)), (0, [], 1, ["A.JPG"]))
            s.assertEqual(os.stat(os.path.join(b.dir, files(b)[0])).st_ino, inode)
            s.assertEqual((b.run().synced_photos, b.get, s.names(b)), (0, 0, ["A.JPG"]))

    def test_same_size_but_other_content(s):
        b = s.box(photo(1, 9, name="A.JPG"), conflict="rename")
        path = s.put(b, "A.JPG", b"different")
        b.run()
        s.assertEqual((b.get, s.names(b)), (1, ["A.JPG", "A_1.JPG"]))
        with open(path, "rb") as f:
            s.assertEqual(f.read(), b"different")

    def test_link_is_not_taken_over(s):
        b = s.box(photo(1, 9, name="A.JPG"))
        path = s.put(b, "A.JPG", b"")
        os.remove(path)
        with open(os.path.join(b.dir, "own"), "wb") as f:
            f.write(bytes(9))
        os.symlink(os.path.join(b.dir, "own"), path)
        b.run()
        s.assertEqual((b.get, base.sm.all_rows(b.id)), (0, []))

    def test_other_photo_with_the_same_content(s):
        first, second = photo(1, 9, name="A.JPG"), photo(2, 9, name="A.JPG")
        second._asset["fields"]["assetDate"] = first._asset["fields"]["assetDate"]
        b = s.box(first)
        b.run()
        b.svc.full_library.p.append(s.real(second))
        p = b.run()
        s.assertEqual((b.get, p.warnings, s.names(b)), (0, [], ["A.JPG", "A_1.JPG"]))
        s.assertEqual(len({os.stat(os.path.join(b.dir, f)).st_ino for f in files(b)}), 1)
        p = b.run()
        s.assertEqual((b.get, p.files_changed, s.names(b)), (0, 0, ["A.JPG", "A_1.JPG"]))

    def test_same_content_with_another_date_is_a_file_of_its_own(s):
        b = s.box(photo(1, 9, name="A.JPG"))
        b.run()
        b.svc.full_library.p.append(s.real(photo(2, 9, name="A.JPG")))
        b.run()
        s.assertEqual((b.get, s.names(b)), (1, ["A.JPG", "A_1.JPG"]))
        s.assertEqual(b.run().files_changed, 0)

    def test_changed_file_is_not_linked(s):
        first, second = photo(1, 9, name="A.JPG"), photo(2, 9, name="A.JPG")
        second._asset["fields"]["assetDate"] = first._asset["fields"]["assetDate"]
        b = s.box(first)
        b.run()
        path = os.path.join(b.dir, files(b)[0])
        date = os.stat(path).st_mtime
        with open(path, "wb") as f:
            f.write(b"different")
        os.utime(path, (date, date))
        b.svc.full_library.p.append(s.real(second))
        b.run()
        s.assertEqual((b.get, s.names(b)), (1, ["A.JPG", "A_1.JPG"]))

    def test_live_photo(s):
        # both there / only the photo there / another video in the way
        for video, conflict, get, names in (
                (bytes(5), "skip", 0, ["A.JPG", "A.MOV"]),
                (None, "skip", 1, ["A.JPG", "A.MOV"]),
                (b"other", "rename", 2, ["A.JPG", "A.MOV", "A_1.JPG", "A_1.MOV"])):
            b = s.box(photo(1, 9, name="A.JPG", live=5), conflict=conflict, live_photos=True)
            s.put(b, "A.JPG", bytes(9))
            if video is not None:
                s.put(b, "A.MOV", video)
            b.run()
            s.assertEqual((b.get, s.names(b)), (get, names))
            b.run()
            s.assertEqual((b.get, s.names(b)), (0, names))


class CloneTest(unittest.TestCase):
    """Photos another account has already saved are cloned."""
    box, real, names = SameContentTest.box, SameContentTest.real, SameContentTest.names

    def setUp(s):
        s.clones, s.error, s.boxes = [], None, []

        def ioctl(target, request, source):
            s.assertEqual(request, 0x40049409)
            if s.error:
                raise OSError(s.error, "no clone")
            s.clones.append(source)
            os.write(target, os.pread(source, 1000, 0))

        def clone(account_id, photo, dest, root):
            # Box.run gives all accounts the same settings
            with mock.patch.object(cm, "get_sync_config", lambda i: {
                    "target_dir": next(b.dir for b in s.boxes if b.id == i)}):
                return base.CLONE_SAVED(account_id, photo, dest, root)
        for p in (mock.patch.object(se.fcntl, "ioctl", ioctl), mock.patch.object(se, "_no_clones", set()),
                  mock.patch.object(se, "_clone_saved", clone),
                  mock.patch.object(cm, "get_accounts", lambda real=cm.get_accounts: [
                      a for a in real() if a["id"] in [b.id for b in s.boxes]])):
            p.start()
            s.addCleanup(p.stop)

    def run_box(s, b):
        if b not in s.boxes:
            s.boxes.append(b)
        b.cfg["parallel_downloads"] = 1  # the patches are for all threads
        return b.run()

    def two(s, size=9, **cfg):
        a, b = s.box(photo(1, size, name="A.JPG")), s.box(photo(1, size, name="B.JPG"), **cfg)
        s.run_box(a)
        s.assertEqual(a.get, 1)
        return a, b

    def test_other_account(s):
        a, b = s.two()
        p = s.run_box(b)
        s.assertEqual((b.get, len(s.clones), p.synced_photos, p.warnings, s.names(b)), (0, 1, 1, [], ["B.JPG"]))
        s.assertNotEqual(*(os.stat(os.path.join(x.dir, files(x)[0])).st_ino for x in (a, b)))
        s.assertEqual((s.run_box(b).synced_photos, b.get, len(s.clones)), (0, 0, 1))

    def test_changed_or_missing_file(s):
        for data in (b"different", b"short", None):
            a, b = s.two()
            path = os.path.join(a.dir, files(a)[0])
            os.remove(path)
            if data:
                with open(path, "wb") as f:
                    f.write(data)
            s.run_box(b)
            s.assertEqual((b.get, s.names(b)), (1, ["B.JPG"]))
            s.assertEqual(os.path.getsize(os.path.join(b.dir, files(b)[0])), 9)
            s.boxes.clear()

    def test_file_system_without_clones(s):
        a = s.box(*[photo(i, 9 + i) for i in range(5)])
        b = s.box(*[photo(i, 9 + i) for i in range(5)])
        s.run_box(a)
        se._no_clones.clear()
        s.error = se.errno.EOPNOTSUPP
        s.run_box(b)
        s.assertEqual((b.get, len(files(b)), [f for f in s.names(b) if f.endswith(".part")]), (5, 5, []))
        s.assertIn((a.dir, b.dir), se._no_clones)


class SharedPhotosTest(unittest.TestCase):
    def setUp(s):
        for p in (mock.patch.object(ps, "_RawSession", types.SimpleNamespace(
                      request=lambda ses, m, u, **k: ses.request(m, u, **k))),
                  mock.patch.object(ar.time, "sleep", lambda t: None)):
            p.start()
            s.addCleanup(p.stop)

    def box(s, session, *on):
        b = Box(LibrarySvc(session), selected=dict({"All Photos": False}, **{a: True for a in on}),
                shared_library={"selected": {"All Photos": False}})
        os.makedirs(cm.get_account_dir(b.id), exist_ok=True)
        return b

    def numbers(s, b, album):
        return sorted(int(f[-9:-4]) for f in files(b) if "/%s/" % album in "/" + f)

    def test_shared_and_mixed_albums(s):
        for private_db in (True, False):
            lib = Library({1: ["Mix"], 2: ["Own"], 3: ["Mix"]}, {4: ["Mix", "RAW"], 5: ["RAW"], 6: []}, private_db)
            b = s.box(lib, "Mix", "RAW", "Own")
            p = b.run()
            s.assertEqual((p.status, p.failed_photos, p.warnings, p.total_photos), ("complete", 0, [], 6))
            s.assertEqual([s.numbers(b, a) for a in ("Mix", "RAW", "Own")], [[1, 3, 4], [4, 5], [2]])
            b.run()
            s.assertEqual(b.get, 0)

    def test_only_changes_are_read_again(s):
        lib = Library({1: ["A"]}, {n: ["A"] for n in range(2, 12)})
        b = s.box(lib, "A")
        shown, real = [], lib.answer
        def answer(url, q):
            if url.endswith("changes/zone"):
                shown.append([messages.classify(w)[0] for w in se.SyncProgress.load(b.id).warnings])
            return real(url, q)
        lib.answer = answer
        s.assertEqual(b.run().warnings, [])
        s.assertEqual(shown, [["album_relations_reading"]] * 4)  # told only meanwhile
        s.assertEqual((lib.changes, s.numbers(b, "A")), (4, list(range(1, 12))))
        lib.shared[20] = ["A"]
        lib.log += [("a20-IN-A", True), ("a2-IN-A", False)]
        p = b.run()
        s.assertEqual((lib.changes, p.total_photos, p.warnings), (5, 11, []))
        s.assertIn(20, s.numbers(b, "A"))
        lib.expired = {"13"}
        p = b.run()
        s.assertEqual((lib.changes, p.total_photos, p.warnings), (11, 11, []))

    def test_long_reading_is_not_taken_for_a_crash(s):
        lib = Library({1: ["A"]}, {n: ["A"] for n in range(2, 40)})
        b = s.box(lib, "A")
        file = os.path.join(cm.get_account_dir(b.id), "sync_progress.json")
        ages, real, now = [], lib.answer, [se.time.time()]
        def answer(url, q):
            if url.endswith("changes/zone"):
                ages.append(now[0] - os.stat(file).st_mtime)
                now[0] += 400
            return real(url, q)
        lib.answer = answer
        save = se.SyncProgress.save
        def stamped(p):
            save(p)
            if os.path.exists(file):
                os.utime(file, (now[0], now[0]))
        with mock.patch.object(se.time, "time", lambda: now[0]), mock.patch.object(se.SyncProgress, "save", stamped):
            s.assertEqual(b.run().status, "complete")
        s.assertGreater(len(ages), 10)
        s.assertLess(max(ages), se._STALE_PROGRESS_SECONDS)

    def test_interrupted_reading(s):
        """Not the same as an empty album: a warning, and the next run goes on."""
        lib = Library({1: ["A"]}, {n: ["A"] for n in range(2, 12)})
        lib.break_at = 6
        b = s.box(lib, "A")
        p = b.run()
        s.assertEqual(p.status, "complete")
        s.assertEqual([messages.classify(w) for w in p.warnings], [("album_shared_photos", ["1"])])
        with open(os.path.join(cm.get_account_dir(b.id), ".photos_listed.json")) as f:
            s.assertEqual(json.load(f), {"A": None})
        lib.break_at, lib.changes = None, 0
        p = b.run()
        s.assertEqual((p.warnings, lib.changes, s.numbers(b, "A")), ([], 2, list(range(1, 12))))
        lib.break_lookup = True  # the photos of the main library are still synced
        lib.primary[30] = ["A"]
        lib.log.append(("a30-IN-A", True))
        p = b.run()
        s.assertEqual([messages.classify(w) for w in p.warnings], [("album_shared_photos", ["1"])])
        s.assertEqual((p.total_photos, s.numbers(b, "A")), (2, [*range(1, 12), 30]))

    def test_nothing_to_read(s):
        """No Shared Library or no album ticked: no additional requests."""
        for lib, on in ((Library({1: ["A"]}, None), ["A"]), (Library({1: ["A"]}, {2: ["A"]}), [])):
            b = s.box(lib, *on)
            s.assertEqual((b.run().warnings, lib.changes, lib.lookups), ([], 0, []))
        lib = Library({1: ["A"]}, {2: []})
        b = s.box(lib, "A")
        lib.uncounted = 5  # says nothing about photos of the Shared Library
        b.run()
        s.assertEqual((lib.changes, lib.lookups), (1, [("SharedSync-1", 1)]))
        b.run()
        s.assertEqual((lib.changes, lib.lookups), (2, [("SharedSync-1", 1)]))

    def test_count_includes_moved_photos(s):
        lib = Library({1: ["A"]}, {2: ["A"], 3: ["A"]})
        lib.uncounted = 9
        b = s.box(lib, "A")
        b.run()
        s.assertEqual(s.numbers(b, "A"), [1, 2, 3])

    def test_no_warning_if_only_the_count_is_wrong(s):
        lib = Library({1: ["A"]}, {n: ["A"] for n in range(2, 12)})
        lib.moved = set(range(2, 32))  # 12 to 31 were deleted in the Shared Library
        lib.log += [("a%d-IN-A" % n, True) for n in range(12, 40)]  # 32 to 39: no record at all
        lib.uncounted = 38
        b = s.box(lib, "A")
        s.assertEqual((b.run().warnings, s.numbers(b, "A")), ([], list(range(1, 12))))
        with open(os.path.join(cm.get_account_dir(b.id), ".photos_listed.json")) as f:
            s.assertEqual(len(json.load(f)["A"]), 11)
        lib.lost = set(range(50, 57))  # photos Apple does not list
        lib.log += [("a%d-IN-A" % n, True) for n in lib.lost]
        s.assertEqual([messages.classify(w) for w in b.run().warnings], [("photos_list_short", ["18", "A", "11"])])
        # Not possible to check: the warning stays
        with mock.patch.object(LibrarySvc, "count_primary_assets", side_effect=RuntimeError):
            s.assertEqual([messages.classify(w) for w in b.run().warnings],
                          [("photos_list_short", ["46", "A", "11"])])

    def test_hidden_and_deleted(s):
        lib = Library({}, {1: ["A"], 2: ["A"], 3: ["A"]})
        lib.hidden, lib.trash = {1}, {2}
        b = s.box(lib, "A")
        s.assertEqual((b.run().total_photos, s.numbers(b, "A")), (1, [3]))

    def test_known_photos_are_not_looked_up_again(s):
        lib = Library({1: ["A"]}, {n: ["A"] for n in range(2, 22)})
        b = s.box(lib, "A")
        looked = []
        real = LibrarySvc.find_shared_library_assets
        def find(svc, names, on_page=None):
            looked.append(len(names))
            return real(svc, names, on_page)
        with mock.patch.object(LibrarySvc, "find_shared_library_assets", find):
            def run():
                looked.clear()
                p = b.run()
                s.assertEqual(p.warnings, [])
                return looked[:], p.total_photos
            s.assertEqual(run(), ([21], 21))
            s.assertEqual(run(), ([0], 21))
            lib.shared[30] = ["A"]
            lib.log.append(("a30-IN-A", True))
            s.assertEqual(run(), ([1], 22))
            lib.trash = set(range(2, 12))  # noticed while syncing, not reported as missing
            s.assertEqual(run(), ([0], 22))
            s.assertEqual(run(), ([0], 12))
            lib.trash = {12}
            later = se.time.time() + ar.CHECK_AGAIN + 9
            with mock.patch.object(ar.time, "time", lambda: later):
                s.assertEqual(run(), ([22], 21))  # all again: ten are back, one is gone
                del lib.primary[1]
                lib.shared[1] = ["A"]  # moved to the Shared Library
                s.assertEqual(run(), ([2], 21))

    def test_stop_while_looking_up(s):
        lib = Library({}, {n: ["A"] for n in range(1, 9)})
        svc = LibrarySvc(lib)
        b = s.box(lib, "A")
        s.assertEqual(ar.prepare(b.id, svc, [svc.albums["A"]], lambda: bool(lib.changes >= 3)), [])
        s.assertEqual(lib.lookups, [])

    def test_big_album_apple_counts_wrong(s):
        lib = Library({n: ["A"] for n in range(1, 30)}, {n: ["A"] for n in range(100, 1200)})
        lib.uncounted, lib.page = 60, 500
        b = s.box(lib, "A")
        # those only in the count are not in the relations either: look up all the same
        lib.log += [("x%d-IN-A" % n, True) for n in range(70)]
        s.assertEqual(b.run().status, "complete")
        s.assertEqual(s.numbers(b, "A"), [*range(1, 30), *range(100, 1200)])

    def test_paging(s):
        lib = Library({n: ["A"] for n in range(5)}, {n: ["A"] for n in range(10, 17)})
        svc = LibrarySvc(lib)
        album = svc.albums["A"]
        album.shared_assets = svc.find_shared_library_assets(["a%d" % n for n in range(20)])
        want = [*range(10, 17), *range(5)]
        s.assertEqual(album.photo_count, 12)
        for limit in (1, 3, 5, 100):
            for direction, at, step in (("ASCENDING", 0, 1), ("DESCENDING", 11, -1)):
                got = []
                while at >= 0:
                    page = album.photos(limit=limit, offset=at, direction=direction)
                    if not page:
                        break
                    s.assertLessEqual(len(page), limit)
                    got += [int(p.id[1:]) for p in page]
                    at += step * len(page)
                s.assertEqual(got[::step], want, (limit, direction))

    def test_links_are_renewed_in_the_right_zone(s):
        lib = Library({1: ["A"]}, {2: ["A"]})
        svc = LibrarySvc(lib)
        album = svc.albums["A"]
        album.shared_assets = [("a2", "r2")]
        photos = album.photos()+ album.photos(offset=1)
        lib.lookups.clear()
        s.assertEqual(set(album.refresh_urls(photos)), {"r1", "r2"})
        s.assertEqual(sorted(lib.lookups), [("PrimarySync", 1), ("SharedSync-1", 1)])

    def test_albums_tab_reads_nothing_new(s):
        lib = Library({1: ["A"]}, {2: ["A"], 3: ["A"]})
        b = s.box(lib, "A")
        b.run()
        lib.changes = 0
        album = ha._find_album(b.id, LibrarySvc(lib), "A")
        s.assertEqual((album.photo_count, len(album.photos(limit=2)), lib.changes), (3, 2, 0))

    def test_shared_photos_apple_counts_too(s):
        """Listed by both libraries, or only counted: neither counts twice."""
        for own, both, uncounted in ((26, 48, 0), (0, 0, 16), (0, 16, 0), (3, 2, 4)):
            shared = both + uncounted
            lib = Library({n: ["A"] for n in range(own)}, {n: ["A"] for n in range(100, 100 + shared)})
            lib.both, lib.uncounted = set(range(100, 100 + both)), uncounted
            b = s.box(lib, "A")
            p = b.run()
            s.assertEqual((p.total_photos, len(files(b)), p.warnings), (own + shared,) * 2 + ([],))
            svc = LibrarySvc(lib)
            seen, at = [], 0
            with mock.patch.object(ha, "_get_authenticated_client", lambda p: (
                    types.SimpleNamespace(api=types.SimpleNamespace(photos=svc)), None)):
                while True:
                    params = dict(action="photos", account_id=b.id, album="A", limit="10", offset=str(at))
                    d = ha.handle(types.SimpleNamespace(getvalue=lambda k, x="": params.get(k, x)))["data"]
                    s.assertEqual((d["total"], d["end"], d["repeats"]), (own + shared, own + 2 * shared, True))
                    if not d["photos"]:
                        break
                    seen += [x["id"] for x in d["photos"]]
                    at += d["count"]
            s.assertEqual((len(seen), len(set(seen))), (own + shared + both, own + shared))

    def test_count_without_all_relations(s):
        """Not read completely: they say nothing about the number of photos."""
        album = LibrarySvc(Library({1: ["A"]}, {2: ["A"]})).albums["A"]
        state = {"complete": False, "albums": {"A": ["a2"]}, "shared": {"A": {"found": [["a2", "r2"]]}}}
        ar._apply(state, album)
        s.assertEqual(album.photo_count, 2)
        state["complete"] = True  # and never below Apple's count
        album._photo_count = 5
        ar._apply(state, album)
        s.assertEqual((album.photo_count, album.positions, album.primary_count), (5, 6, 5))

    def test_space(s):
        """Only photos no library of this run has take additional space."""
        lib = Library({1: ["A"]}, {n: ["A"] for n in range(2, 6)})
        svc = LibrarySvc(lib)
        b = s.box(lib, "A")
        svc.albums["A"].shared_assets = svc.find_shared_library_assets(["a%d" % n for n in range(2, 6)])
        plan = [("All Photos", "photostream", "", 0, 0), ("A", "albums", "A", 5, 0)]
        need = lambda plan: photo_space.estimate(b.id, svc, plan, b.cfg, b.dir, "Shared")
        s.assertGreater(need(plan), 0)
        s.assertEqual(need(plan + [("All Photos", "shared_library", "", 0, 0)]), 0)


if __name__ == "__main__":
    unittest.main()
