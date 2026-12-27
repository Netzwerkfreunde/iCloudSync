"""Folders by who added a photo to the Shared Library (shared_people.py)."""
import os
import sys
import tempfile
import time
import types
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
LIB = os.path.join(HERE, "..", "..", "spk", "icloudsync", "src", "lib")
sys.path[:0] = [LIB, os.path.join(LIB, "vendor")]
import config_manager as cm, move_engine, photos_app, shared_people as sp, sync_manifest as sm  # noqa: E401,E402
from pyicloud_ipd.services.photos import PhotosService  # noqa: E402

ME, ANNA, EVE = "_me", "_anna", "_eve"
LABELS = ["From {0}", "New from {0}"]
DAY = 86400


class Library:
    """The parts of PhotosService that are used. log: changes, a token is a position in it."""
    has_shared_library = True
    shared_library_zone_name = "SharedSync-1"

    class TokenExpired(Exception):
        pass

    def __init__(s):
        s.log, s.me, s.expired, s.reads = [], ME, set(), []

    def own_user_id(s):
        return s.me

    def add(s, n, *people, days=100):
        s.log.append(("a%d" % n, "m%d" % n, int((time.time() - days * DAY) * 1000), list(people)))

    def shared_library_changes(s, token):
        s.reads.append(token)
        if token in s.expired:
            raise s.TokenExpired()
        start = int(token or 0)
        return s.log[start:start + 2], str(min(len(s.log), start + 2)), start + 2 < len(s.log)


class Base(unittest.TestCase):
    def setUp(s):
        t = tempfile.TemporaryDirectory()
        s.addCleanup(t.cleanup)
        s.tmp = os.path.realpath(t.name)
        s.root = s.tmp + "/Photos"
        os.makedirs(s.root + "/Shared")
        accounts = [{"id": "x", "owner": "me"}, {"id": "y", "owner": "anna"}]
        for name, value in (("get_account_dir", lambda i: s.tmp + "/" + i), ("get_accounts", lambda: accounts),
                            ("get_account", lambda i: next(a for a in accounts if a["id"] == i))):
            p = mock.patch.object(cm, name, value)
            p.start()
            s.addCleanup(p.stop)
        for i in "xy":
            os.makedirs(s.tmp + "/" + i)
        sp._save("y", dict(sp._load("y"), me=ANNA))
        s.lib = Library()

    def photo(s, n, *people, name=None, days=100, suffixes=("",)):
        s.lib.add(n, *people, days=days)
        for x in suffixes:
            path = "%s/Shared/2026/%s" % (s.root, name or "IMG_%d%s.HEIC" % (n, x.replace("#", "_")))
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w") as f:
                f.write("photo %d%s" % (n, x))
            sm.mark_synced("x", "m%d%s" % (n, x), "All Photos", os.path.basename(path), path)

    def sync(s, labels=LABELS, **k):
        return sp.after_sync("x", s.lib, s.root, labels, **k)

    def tree(s, top="Albums"):
        return sorted(os.path.relpath(os.path.join(d, f), s.root + "/" + top)
                      for d, _, fs in os.walk(s.root + "/" + top) for f in fs)


class PeopleTest(Base):
    def test_folders(s):
        s.photo(1, ANNA, suffixes=("", "#live", "#edited"))
        s.photo(2, ANNA, days=5)
        s.photo(3, ME)
        s.photo(4, EVE)  # no account here
        s.photo(5, ME, ANNA)
        albums = s.sync()
        s.assertEqual(s.tree(), ["From anna/2026/IMG_1.HEIC", "From anna/2026/IMG_1_edited.HEIC",
                                 "From anna/2026/IMG_1_live.HEIC", "From anna/2026/IMG_5.HEIC",
                                 "From anna/New from anna/2026/IMG_2.HEIC"])
        top = s.root + "/Albums/From anna"
        s.assertEqual(albums, {top: "From anna", top + "/New from anna": "New from anna"})
        s.assertTrue(os.path.samefile(top + "/2026/IMG_1.HEIC", s.root + "/Shared/2026/IMG_1.HEIC"))

    def test_only_changes_are_read(s):
        for n in range(5):
            s.photo(n, ANNA)
        s.sync()
        s.assertEqual(s.lib.reads, [None, "2", "4"])
        s.photo(9, ANNA)
        s.sync()
        s.assertEqual(s.lib.reads[3:], ["5"])
        s.lib.expired = {"6"}
        s.assertEqual(len(s.sync() and s.tree()), 6)
        s.assertEqual(s.lib.reads[4:], ["6", None, "2", "4"])

    def test_no_longer_new(s):
        s.photo(1, ANNA, days=5)
        s.sync()
        new = s.root + "/Albums/From anna/New from anna"
        ino = os.stat(new + "/2026/IMG_1.HEIC").st_ino
        later = time.time() + 40 * DAY
        with mock.patch.object(sp.time, "time", lambda: later), \
                mock.patch.object(sp.os, "link", side_effect=AssertionError("moved, not linked again")):
            s.sync()
        s.assertEqual(s.tree(), ["From anna/2026/IMG_1.HEIC"])
        s.assertEqual(os.stat(s.root + "/Albums/From anna/2026/IMG_1.HEIC").st_ino, ino)
        s.assertEqual(os.listdir(new), [])  # stays for the album

    def test_gone_from_the_library(s):
        s.photo(1, ANNA)
        s.photo(2, ANNA)
        s.sync()
        s.lib.log.append(("a1", None, 0, []))
        s.sync()
        s.assertEqual(s.tree(), ["From anna/2026/IMG_2.HEIC"])
        s.assertEqual(len(s.tree("Shared")), 2)  # the photo itself is never touched

    def test_last_copy_stays(s):
        s.photo(1, ANNA)
        s.sync()
        os.remove(s.root + "/Shared/2026/IMG_1.HEIC")
        s.lib.log.append(("a1", None, 0, []))
        s.sync()
        s.sync(None)
        s.assertEqual(s.tree(), ["From anna/2026/IMG_1.HEIC"])

    def test_what_the_user_did_stays(s):
        s.photo(1, ANNA)
        s.photo(2, ANNA)
        s.photo(3, ANNA)
        folder = s.root + "/Albums/From anna/2026/"
        os.makedirs(folder)
        with open(folder + "IMG_3.HEIC", "w") as f:
            f.write("mine")
        s.sync()
        os.remove(folder + "IMG_1.HEIC")  # does not come back
        os.remove(folder + "IMG_2.HEIC")
        with open(folder + "IMG_2.HEIC", "w") as f:
            f.write("mine")
        s.sync()
        s.sync(None)
        s.assertEqual(s.tree(), ["From anna/2026/IMG_2.HEIC", "From anna/2026/IMG_3.HEIC"])
        for n in (2, 3):
            with open(folder + "IMG_%d.HEIC" % n) as f:
                s.assertEqual(f.read(), "mine")

    def test_new_version(s):
        s.photo(1, ANNA)
        s.sync()
        source = s.root + "/Shared/2026/IMG_1.HEIC"
        with open(source + "x", "w") as f:
            f.write("edited")
        os.replace(source + "x", source)
        s.sync()
        s.assertTrue(os.path.samefile(source, s.root + "/Albums/From anna/2026/IMG_1.HEIC"))

    def test_symbolic_link(s):
        s.photo(1, ANNA)
        os.makedirs(s.tmp + "/other")
        os.makedirs(s.root + "/Albums")
        os.symlink(s.tmp + "/other", s.root + "/Albums/From anna")
        try:
            s.sync()
        except OSError:
            pass
        s.assertEqual(os.listdir(s.tmp + "/other"), [])

    def test_name_of_an_album(s):
        s.photo(1, ANNA)
        s.assertEqual(s.sync(taken={"Albums/From anna"}), {})
        s.assertEqual(s.tree(), [])

    def test_off(s):
        s.photo(1, ANNA)
        s.sync()
        s.sync(None)
        s.assertEqual(s.tree(), [])
        s.assertEqual(len(s.tree("Shared")), 1)

    def test_id_is_left_for_the_others(s):
        s.sync(None)
        s.assertEqual(sp._names(ANNA), {ME: "me"})
        s.assertEqual(s.lib.reads, [])

    def test_person_signs_in_later(s):
        s.photo(1, EVE)
        s.assertEqual(s.sync(), {})
        sp._save("y", dict(sp._load("y"), me=EVE))
        s.assertEqual(len(s.sync()), 2)

    def test_immich(s):
        client, calls = mock.Mock(), []
        client.tag.side_effect = lambda v: calls.append(v) or "t1"
        client.tag_assets.side_effect = lambda t, ids: calls.append(ids)
        s.photo(1, ANNA, suffixes=("", "#edited"))
        s.photo(2, ME)
        s.photo(3, ANNA)  # not in Immich
        for r in ("m1", "m1#edited", "m2"):
            sm.immich_mark("x", r, "uploaded", asset_id="i-" + r)
        k = {"labels": None, "immich": (client, "Shared/From {0}")}
        s.assertEqual(s.sync(**k), {})
        s.assertEqual(calls, ["Shared/From anna", ["i-m1", "i-m1#edited"]])
        s.assertEqual(s.tree(), [])
        s.sync(**k)
        s.assertEqual(len(calls), 2)  # once per photo
        sm.immich_mark("x", "m3", "duplicate", asset_id="i-m3")
        client.tag.side_effect = RuntimeError("away")
        s.assertEqual(len(s.sync(immich=k["immich"])), 2)  # the albums do not depend on it
        client.tag.side_effect = lambda v: "t1"
        s.sync(**k)
        s.assertEqual(calls[2:], [["i-m3"]])

    def test_labels(s):
        s.assertEqual(sp._component("../{0}/x", "a/b"), "_a_b_x")
        s.assertEqual(sp._component("Von", "anna"), "Von anna")

    def test_move_to_another_folder(s):
        s.photo(1, ANNA)
        s.sync()
        with mock.patch.object(move_engine.xmp_sidecar, "follow"):
            s.assertEqual(move_engine.run_move("x", s.root, s.tmp + "/New").status, "complete")
        s.assertFalse(os.path.exists(s.root))
        s.root = s.tmp + "/New"
        s.sync()
        s.assertEqual(s.tree(), ["From anna/2026/IMG_1.HEIC"])


class SwitchTest(Base):
    def test_switch(s):
        s.assertIsNone(photos_app.people_labels("x"))
        photos_app.set_enabled("x", False, True, LABELS)
        s.assertIsNone(photos_app.people_labels("x"))
        photos_app.set_enabled("x", True, True, ["Von {0}", "Neu von {0}"])
        s.assertEqual(photos_app.people_labels("x"), ["Von {0}", "Neu von {0}"])
        photos_app.save("x", dict(photos_app.load("x"), done=["/a", "/p"], people_done=["/p"]))
        photos_app.set_enabled("x", True, False)
        s.assertEqual(photos_app.load("x")["done"], ["/a", "/p"])
        photos_app.set_enabled("x", True, True, LABELS)  # on again: that album may come back
        s.assertEqual(photos_app.load("x")["done"], ["/a"])

    def test_albums(s):
        photos_app.set_enabled("x", True, True, LABELS)
        s.photo(1, ANNA)
        people, asked = s.sync(), []

        def ask(request):
            asked.extend(request["albums"])
            return {"created": [a["path"] for a in request["albums"]]}
        with mock.patch.object(photos_app, "_ask", ask):
            photos_app.after_sync("x", [], s.root, people)
            photos_app.after_sync("x", [], s.root, people)
        s.assertEqual([a["name"] for a in asked], ["From anna", "New from anna"])
        s.assertEqual(len(photos_app.load("x")["people_done"]), 2)


class ServiceTest(unittest.TestCase):
    def service(s, answer):
        svc = PhotosService.__new__(PhotosService)
        svc.params, svc._service_endpoint, svc._shared_endpoint = {}, "/private", "/shared"
        svc._shared_library_zone, svc._shared_library_uses_shared_db = {"zoneName": "SharedSync-1"}, True
        svc.asked = []

        def post(url, **k):
            svc.asked.append(url)
            return types.SimpleNamespace(json=lambda: answer)
        svc.session = types.SimpleNamespace(post=post, get=lambda url, **k: types.SimpleNamespace(json=lambda: answer))
        return svc

    def test_changes(s):
        def asset(name, **fields):
            return {"recordName": name, "recordType": "CPLAsset", "fields": dict(
                {k: {"value": v} for k, v in fields.items()}, masterRef={"value": {"recordName": "m" + name}},
                addedDate={"value": 7}, contributors={"value": [{"recordName": ANNA}]})}
        svc = s.service({"zones": [{"syncToken": "t", "moreComing": True, "records": [
            asset("1"), asset("2", isDeleted=1), asset("3", isHidden=1), {"recordName": "4", "deleted": True}]}]})
        records, token, more = svc.shared_library_changes(None)
        s.assertEqual((token, more, svc.asked), ("t", True, ["/shared/changes/zone"]))
        s.assertEqual([r[:2] for r in records], [("1", "m1"), ("2", None), ("3", None), ("4", None)])
        s.assertEqual(records[0][2:], (7, [ANNA]))
        with s.assertRaises(svc.TokenExpired):
            s.service({"zones": [{"serverErrorCode": "BAD_REQUEST", "reason": "Unknown sync continuation type"}]}
                      ).shared_library_changes("t")

    def test_own_id(s):
        s.assertEqual(s.service({"userRecordName": ME}).own_user_id(), ME)
        s.assertRaises(RuntimeError, s.service({}).own_user_id)


if __name__ == "__main__":
    unittest.main()
