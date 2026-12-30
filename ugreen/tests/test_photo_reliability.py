"""
Tests of the notifications and retries after a photo sync, of the warning
before Apple's trust ends, of RAW+JPEG pairs and of the edited versions of duplicates.

Uses the made-up iCloud account of test_photo_checks.
"""

import http.cookiejar, os, sys, time, types, unittest
from unittest import mock

import test_photo_checks as base
from test_edited_photos import edit, files, path
from test_photo_checks import SRC, Album, Box, Svc, cm, icloud_client, notifier, photo, se, sm

sys.path.insert(0, os.path.join(SRC, "bin"))
import photo_outcome
import requests
import scheduler
from pyicloud_ipd import base as pb
from pyicloud_ipd.services import photos as ps

DAY = 86400


def pair(p, size=333, kind="com.adobe.raw-image"):
    p._master["fields"].update({
        "resOriginalAltRes": {"value": {"size": size, "fileChecksum": "p" + p.id,
                                        "downloadURL": "https://x/p%s?s=%d" % (p.id, size)}},
        "resOriginalAltFileType": {"value": kind}})
    p._parse()
    return p


def copy_of(p, asset="copy", version=9, size=555):
    """Duplicated in Photos: another asset of the same master."""
    c = ps.PhotoAsset(p._master, {"recordName": asset, "fields": {"assetDate": {"value": p.created}}})
    return edit(c, version, size)


class OutcomeTest(unittest.TestCase):
    def setUp(s):
        s.b = Box(Svc(Album("All Photos", [photo(1, 100), photo(2, 100)])))

    def kinds(s):
        found, s.b.notes = [k for k, _ in s.b.notes], []
        return found

    def breaks(s, error):
        def fail():
            raise error
        s.b.svc.refresh_albums = fail

    def wait(s, interval=6 * 3600):
        return photo_outcome.retry_after(s.b.id, interval)

    def test_failure_is_told_at_once(s):
        s.breaks(RuntimeError("boom\nmore"))
        s.assertEqual(s.b.run().status, "error")
        s.assertEqual(s.b.notes, [("photo_failed", ["a@example.com", "boom"])])

    def test_outage_is_told_after_three_runs(s):
        s.breaks(requests.exceptions.ConnectionError("x"))
        told = []
        for _ in range(3):
            s.b.run()
            told.append(s.kinds())
        s.assertEqual(told, [[], [], ["photo_failed"]])

    def test_waits_longer_each_time(s):
        s.assertEqual(s.wait(), 6 * 3600)
        s.breaks(RuntimeError("boom"))
        waits = []
        for _ in range(7):
            s.b.run()
            waits.append(s.wait() // 60)
        s.assertEqual(waits, [10, 20, 40, 80, 160, 320, 360])
        s.assertEqual(s.wait(300), 300)
        s.assertEqual(s.wait(0), 0)  # by hand only
        s.b.svc.refresh_albums = lambda: None
        s.b.run()
        s.assertEqual(s.wait(), 6 * 3600)

    def test_scheduler_is_due_earlier(s):
        folder = cm.get_account_dir(s.b.id)
        os.makedirs(folder, exist_ok=True)
        for name in (".first_sync_done", ".last_scheduled_run"):
            open(os.path.join(folder, name), "w").close()
        ago = time.time() - 700
        os.utime(os.path.join(folder, ".last_scheduled_run"), (ago, ago))
        s.assertFalse(scheduler._due(s.b.id, 6 * 3600))
        s.breaks(RuntimeError("boom"))
        s.b.run()
        s.assertTrue(scheduler._due(s.b.id, 6 * 3600))
        s.assertFalse(scheduler._due(s.b.id, 0))

    def test_crash_counts(s):
        with mock.patch.object(se, "_run_sync_locked", side_effect=KeyError("x")), \
                mock.patch.object(notifier, "notify") as told:
            with s.assertRaises(KeyError):
                se.run_sync(s.b.id)
        s.assertEqual((told.call_args[0][1], s.wait()), ("photo_failed", 600))

    def test_expired_session_has_its_own_message(s):
        cm.update_account(s.b.id, {"status": "re_auth_needed"})
        s.breaks(RuntimeError("boom"))
        s.b.run()
        s.assertEqual((s.kinds(), s.wait()), ([], 6 * 3600))

    def test_missing_photos_are_told_after_two_runs(s):
        s.b.fail = {"https://x/2"}
        s.b.run()
        s.assertEqual(s.kinds(), [])
        s.b.run()
        s.assertEqual(s.b.notes, [("photo_incomplete", ["a@example.com", 1])])
        s.b.notes = []
        s.b.fail = set()
        s.b.run()
        s.assertEqual((s.kinds(), photo_outcome._load(s.b.id)["incomplete"]), ([], 0))

    def test_stop_says_nothing(s):
        p = se.SyncProgress(s.b.id)
        p.status, p.failed_photos = "stopped", 5
        photo_outcome.record(s.b.id, p)
        s.assertEqual((s.b.notes, s.wait()), ([], 6 * 3600))

    def unread(s, album, box):
        """Three runs with a list that breaks off, then one that works."""
        real, told = album.photos, []

        def broken(limit=100, offset=0, direction="ASCENDING"):
            if offset >= 100:
                raise RuntimeError("Apple's list")
            return real(limit, offset, direction)

        s.b = box
        album.photos = broken
        with mock.patch.object(se.time, "sleep"):
            for _ in range(3):
                s.assertEqual(box.run().status, "complete")
                told.append(s.kinds())
        s.assertEqual((told, s.wait()), ([[], [], ["photo_failed"]], 2400))
        album.photos = real
        box.run()
        s.assertEqual((s.kinds(), s.wait()), ([], 6 * 3600))

    def test_list_breaks_off(s):
        album = Album("All Photos", [photo(i, 100) for i in range(250)])
        s.unread(album, Box(Svc(album)))

    def test_list_breaks_off_on_several_tracks(s):
        album = Album("Trip", [photo(i, 100) for i in range(1100)])
        s.unread(album, Box(Svc(Album("All Photos", []), {"Trip": album}),
                            selected={"All Photos": False, "Trip": True}))

    def test_album_list_unreadable(s):
        s.b = Box(Svc(Album("All Photos", [photo(1, 100)])), selected={"All Photos": True, "Trip": True})
        s.b.svc.legacy_album_keys = None
        s.assertEqual((s.b.run().status, s.wait()), ("complete", 600))

    def test_no_addresses_in_messages(s):
        raw = ("HTTPSConnectionPool(host='setup.icloud.com', port=443): Max retries exceeded with url: "
               "/setup/ws/1/validate?clientId=ABC-1&dsid=12345 (Caused by X)")
        for text in (raw, "403 for https://p1.icloud.com/B/secret?o=key", "clientId=ABC-1 dsid=12345",
                     "The shared albums could not be read: " + raw):
            sent = notifier.error_text(text)
            for part in ("ABC-1", "12345", "secret", "key"):
                s.assertNotIn(part, sent)
        s.breaks(requests.exceptions.ConnectionError(raw))
        s.assertTrue(s.b.run().error.startswith("Could not reach Apple's iCloud servers."))

    def test_texts(s):
        with mock.patch.object(notifier, "_dsm_language", return_value="ger"):
            s.assertIn("voll", notifier.error_text("Disk full — sync aborted"))
            s.assertEqual(notifier.error_text("Trip: the photo list could not be read completely"),
                          "Trip: Die Fotoliste konnte nicht vollständig gelesen werden")
            title, text = notifier.render("photo_failed_title", "photo_failed_msg", ["a@b", "X"])
        s.assertEqual((title, text), ("iCloud Fotos: Sync fehlgeschlagen",
                                      "Der Foto-Sync von a@b ist fehlgeschlagen: X"))
        for lang in ("enu", "ger", "nld", "chs"):
            texts = notifier._load_texts(lang)
            for key in ("photo_failed_title", "photo_failed_msg", "photo_incomplete_title", "photo_incomplete_msg"):
                s.assertIn(key, texts, lang)


class TrustTest(unittest.TestCase):
    def setUp(s):
        s.b = Box(Svc(Album("All Photos", [])))
        s.dir = cm.get_account_dir(s.b.id)
        os.makedirs(s.dir, exist_ok=True)

    def trust(s, api, days):
        api.session.cookies.set_cookie(http.cookiejar.Cookie(
            0, "X-APPLE-WEBAUTH-HSA-TRUST", "t", None, False, ".icloud.com", True, True, "/", True,
            True, int(time.time() + days * DAY), False, None, None, {}))

    def api(s, days):
        api = pb.PyiCloudService("com", "a@example.com", cookie_directory=s.dir, auto_authenticate=False)
        api.data = {"dsInfo": {"hsaVersion": 2, "hasICloudQualifyingDevice": True, "dsid": "1"},
                    "hsaTrustedBrowser": True, "webservices": {"x": 1}}
        api.session_data["session_token"] = "old"
        if days is not None:
            s.trust(api, days)
        return api

    def client(s, api):
        c = icloud_client.ICloudClient(s.b.id, "a@example.com")
        c.api = api
        return c

    def saved(s):
        return cm.get_account(s.b.id).get("trust_expires")

    def test_date_is_noted(s):
        api = s.api(40)
        api.trust_session = mock.Mock()
        s.client(api)._note_trust()
        s.assertAlmostEqual(s.saved(), time.time() + 40 * DAY, delta=60)
        s.trust(api, 5)
        s.client(api)._note_trust()
        s.assertAlmostEqual(s.saved(), time.time() + 5 * DAY, delta=60)
        api.trust_session.assert_not_called()

    def test_warning_uses_the_real_date(s):
        def told(**acc):
            with mock.patch.object(notifier, "notify") as n:
                scheduler._check_auth_notifications(dict({"id": s.b.id, "apple_id": "a", "status": "authenticated"}, **acc))
            return n.call_args and n.call_args[1]["args"][1]
        now = time.time()
        s.assertIsNone(told(authenticated_at=now - 70 * DAY))  # was a false alarm
        s.assertIsNone(told(authenticated_at=now - 70 * DAY, trust_expires=now + 30 * DAY))
        s.assertIsNone(told(trust_expires=now - DAY))
        s.assertEqual(told(trust_expires=now + 5.5 * DAY), 5)

    def test_unknown_date(s):
        s.client(s.api(None))._note_trust()
        s.assertIsNone(s.saved())


class PairTest(unittest.TestCase):
    def box(s, photos, **cfg):
        cfg.setdefault("raw_pairs", True)
        return Box(Svc(Album("All Photos", photos)), **cfg)

    def test_off_by_default(s):
        s.assertIs(base.SYNC_CONFIG("none")["raw_pairs"], False)
        b = s.box([pair(photo(1, 100))], raw_pairs=False)
        b.run()
        s.assertEqual(files(b), {"IMG_00001.JPG": 100})

    def test_saved_next_to_the_first(s):
        raw = pair(photo(2, 100, name="B.CR2"), 44, "public.jpeg")
        b = s.box([pair(photo(1, 100)), raw, photo(3, 100)])
        p = b.run()
        s.assertEqual(files(b), {"IMG_00001.JPG": 100, "IMG_00001.DNG": 333, "B.CR2": 100, "B.JPG": 44,
                                 "IMG_00003.JPG": 100})
        s.assertEqual((p.synced_photos, p.failed_photos, p.warnings), (3, 0, []))
        s.assertEqual((sm.get_stats(b.id)["total_synced"], sm.count_unique_records(b.id)), (3, 3))
        b.run()
        s.assertEqual(b.get, 0)
        s.assertEqual(base.pc.check_files(b.id)["checked"], 5)

    def test_switched_on_later_and_missing_file(s):
        b = s.box([pair(photo(1, 100))], raw_pairs=False)
        b.run()
        b.cfg["raw_pairs"] = True
        b.run()
        s.assertEqual((b.get, len(files(b))), (1, 2))
        os.remove(path(b, "IMG_00001.DNG"))
        b.run()
        s.assertEqual((b.get, len(files(b))), (1, 2))

    def test_name_of_the_own_photo(s):
        """Both files are called A.JPG: the second one gets another name."""
        for later in (False, True):
            b = s.box([pair(photo(1, 100, name="A.JPG"), kind="public.jpeg")], raw_pairs=not later)
            b.run()
            b.cfg["raw_pairs"] = True
            b.run()
            s.assertEqual(files(b), {"A.JPG": 100, "A_1.JPG": 333})
            b.run()
            s.assertEqual(b.get, 0)

    def test_foreign_file_is_kept(s):
        b = s.box([pair(photo(1, 100))], raw_pairs=False)
        b.run()
        with open(os.path.join(os.path.dirname(path(b, "IMG_00001.JPG")), "IMG_00001.DNG"), "w") as f:
            f.write("mine")
        b.cfg["raw_pairs"] = True
        b.run()
        s.assertEqual(files(b)["IMG_00001.DNG"], 4)

    def test_with_edit_and_live_photo(s):
        b = s.box([edit(pair(photo(1, 100, name="A.HEIC", live=50)))], edited_photos=True, live_photos=True)
        b.run()
        s.assertEqual(files(b), {"A.HEIC": 100, "A.DNG": 333, "A.MOV": 50, "A_edited.JPG": 777})
        b.run()
        s.assertEqual(b.get, 0)

    def test_space(s):
        b = s.box([pair(photo(1, 100))])
        s.assertEqual(base.photo_space._sample_average(b.svc.full_library, 1, b.cfg), 433)


class ExpungedTest(unittest.TestCase):
    def gone(s, p):
        """What Apple still lists of a photo that was deleted for good."""
        fields = {"isDeleted": {"value": 1}, "isExpunged": {"value": 1}}
        return ps.PhotoAsset({"recordName": p._master["recordName"], "fields": dict(fields)},
                             {"recordName": p._asset["recordName"], "fields": dict(fields)})

    def test_neither_failed_nor_saved_again(s):
        first, second = photo(1, 100), photo(2, 100)
        b = Box(Svc(Album("All Photos", [first, second, photo(3, 100)])))
        b.run()
        rows = sm.all_rows(b.id)
        b.svc.full_library.p[:2] = [s.gone(first), s.gone(second)]
        b.svc.full_library.p.append(s.gone(photo(4, 100)))  # never saved
        for _ in range(2):
            p = b.run()
            s.assertEqual((p.status, p.failed_photos, p.warnings, b.get), ("complete", 0, [], 0))
        s.assertEqual(sorted(files(b)), ["IMG_00001.JPG", "IMG_00002.JPG", "IMG_00003.JPG"])
        s.assertEqual(sm.all_rows(b.id), rows)

    def test_file_checks_and_free_space(s):
        """The saved file is still checked; nothing of the photo is expected."""
        first = pair(photo(1, 100, live=50))
        b = Box(Svc(Album("All Photos", [first, photo(2, 100)])))
        b.run()
        b.svc.full_library.p[0] = s.gone(first)
        b.cfg.update(live_photos=True, raw_pairs=True, edited_photos=True)
        plan = [("All Photos", "photostream", "", 2, 0)]
        s.assertEqual(base.photo_space.estimate(b.id, b.svc, plan, b.cfg, b.dir, "Shared"), 0)
        s.assertEqual((b.run().warnings, b.get), ([], 0))
        for thorough in (False, True):
            r = base.pc.check_files(b.id, thorough)
            s.assertEqual((r["status"], r["checked"], r["missing"], r["size"], r["content"]), ("done", 2, 0, 0, 0))

    def test_a_missing_file_is_still_a_failure(s):
        p = photo(1, 100)
        del p._master["fields"]["resOriginalRes"]["value"]["downloadURL"]
        s.assertEqual(Box(Svc(Album("All Photos", [p]))).run().failed_photos, 1)


class DuplicateTest(unittest.TestCase):
    def box(s, photos, **cfg):
        cfg.setdefault("edited_photos", True)
        return Box(Svc(Album("All Photos", photos)), **cfg)

    def test_each_edit_is_kept(s):
        first = edit(photo(1, 100))
        b = s.box([first, copy_of(first), copy_of(first, "copy2", 8, 444)])
        p = b.run()
        s.assertEqual(sorted(files(b).values()), [100, 444, 555, 777])
        s.assertEqual((p.synced_photos, p.skipped_photos, p.failed_photos, p.warnings), (1, 2, 0, []))
        # Another order, like in lists read from the end
        b.svc.full_library.p.reverse()
        before = files(b)
        b.run()
        s.assertEqual((b.get, files(b)), (0, before))
        s.assertEqual(sm.count_unique_records(b.id), 1)

    def test_same_photo_twice_in_the_list(s):
        first = edit(photo(1, 100))
        b = s.box([first, first])
        b.run()
        s.assertEqual((b.get, len(files(b))), (2, 2))

    def test_only_the_copy_is_edited(s):
        first = photo(1, 100)
        b = s.box([first, copy_of(first)])
        b.run()
        s.assertEqual(files(b), {"IMG_00001.JPG": 100, "IMG_00001_edited.JPG": 555})

    def test_database_of_rc4(s):
        """One edit is there under the old key and is not loaded again."""
        first = edit(photo(1, 100))
        b = s.box([first])
        b.run()
        conn = sm._connect(b.id)
        conn.execute("DROP TABLE edited_owners")
        conn.commit()
        conn.close()
        b.run()
        s.assertEqual(b.get, 0)
        b.svc.full_library = Album("All Photos", [first, copy_of(first)])
        b.run()
        s.assertEqual((b.get, sorted(files(b).values())), (1, [100, 555, 777]))

    def test_rc4_kept_the_other_edit(s):
        first = edit(photo(1, 100))
        b = s.box([copy_of(first)])
        b.run()
        conn = sm._connect(b.id)
        conn.execute("DELETE FROM edited_owners")
        conn.commit()
        conn.close()
        b.svc.full_library = Album("All Photos", [first, copy_of(first)])
        b.run()
        s.assertEqual(sorted(files(b).values()), [100, 555, 777])
        b.run()
        s.assertEqual(b.get, 0)

    def test_copy_edited_again_with_expired_link(s):
        first = edit(photo(1, 100))
        c = copy_of(first)
        e = ps.EditedAsset(c._master, c._asset, own_key=True)
        s.assertEqual((e.id, e.manifest_id), ("copy", "r1#copy#edited"))
        s.assertTrue(e.renew(copy_of(first, version=10, size=5)._asset))
        s.assertEqual((e.size, e.manifest_id), (5, "r1#copy#edited"))
        s.assertEqual(sm.photo_id(e.manifest_id), "r1")

    def test_page_of_apple(s):
        def asset(name, master):
            return {"recordType": "CPLAsset", "recordName": name, "fields": {"masterRef": {"value": {"recordName": master}}}}
        def master(name):
            return {"recordType": "CPLMaster", "recordName": name, "fields": {}}
        page = [master("m1"), asset("a1", "m1"), master("m2"), asset("a2", "m2"), asset("a3", "m1"),
                asset("a4", "elsewhere"), master("m5")]
        got = [(p.id, (p._asset or {}).get("recordName")) for p in ps._pair_records(page)]
        s.assertEqual(got, [("m1", "a1"), ("m2", "a2"), ("m1", "a3"), ("m5", None)])

    def shared(s, *pages):
        """[(master, asset)] of a list of the shared database, read in steps of two."""
        rec = lambda name: ({"recordType": "CPLMaster", "recordName": name, "fields": {}} if name[0] == "m" else
                            {"recordType": "CPLAsset", "recordName": name,
                             "fields": {"masterRef": {"value": {"recordName": "m" + name[1]}}}})
        service = object.__new__(ps.PhotosService)
        service._shared_album_page = lambda album, at: (
            [rec(n) for n in pages[at or 0].split()], (at or 0) + 1 if (at or 0) + 1 < len(pages) else None)
        album, got = types.SimpleNamespace(), []
        while True:
            part = service._get_shared_album_photos(album, limit=2, offset=len(got))
            if not part:
                return [(p.id, (p._asset or {}).get("recordName")) for p in got]
            got += part

    def test_shared_list(s):
        s.assertEqual(s.shared("m1 a1x a1y m2 a2x"), [("m1", "a1x"), ("m1", "a1y"), ("m2", "a2x")])
        # over several pages, with the main record before or after, or sent again
        s.assertEqual(s.shared("m1 a1x", "a1y m2", "a2x a3x", "m3 m1 a1z m4"),
                      [("m1", "a1x"), ("m1", "a1y"), ("m2", "a2x"), ("m3", "a3x"), ("m1", "a1z"), ("m4", None)])
        s.assertEqual(s.shared("m1 a1x", "m1"), [("m1", "a1x")])

    def test_shared_list_keeps_few_records(s):
        with mock.patch.object(ps.PhotosService, "_SHARED_KEEP_MASTERS", 1):
            s.assertEqual(s.shared("m1 a1x m2 a2x", "a2y a1y"), [("m1", "a1x"), ("m2", "a2x"), ("m2", "a2y")])


if __name__ == "__main__":
    unittest.main()
