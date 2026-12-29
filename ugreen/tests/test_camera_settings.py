"""
Tests of the settings the iPhone camera notes next to a photo (.AAE files).

Uses the made-up iCloud accounts of test_photo_checks and test_free_icloud.
"""

import os, unittest
from unittest import mock

import test_photo_checks as base
import test_free_icloud as free
from test_edited_photos import edit, files, path
from test_photo_checks import Album, Box, Svc, cm, photo, se, sm

import free_icloud as fi, shared_people
from pyicloud_ipd.services.photos import CameraSettingsAsset


def noted(p, size=950, checksum=None):
    p._master["fields"].update({
        "resSidecarOtherRes": {"value": {"size": size, "fileChecksum": checksum or "n" + p.id,
                                         "downloadURL": "https://x/n%s?s=%d" % (p.id, size)}},
        "resSidecarOtherFileType": {"value": "com.apple.photos.apple-adjustment-envelope"}})
    p._parse()
    return p


class SaveTest(unittest.TestCase):
    def box(s, photos, **cfg):
        cfg.setdefault("camera_settings", True)
        return Box(Svc(Album("All Photos", photos)), **cfg)

    def test_off_by_default(s):
        s.assertIs(base.SYNC_CONFIG("none")["camera_settings"], False)
        b = s.box([noted(photo(1, 100))], camera_settings=False)
        b.run()
        s.assertEqual(files(b), {"IMG_00001.JPG": 100})

    def test_next_to_the_photo_and_not_counted(s):
        b = s.box([noted(photo(1, 100, name="A.DNG")), photo(2, 100)])
        p = b.run()
        s.assertEqual(files(b), {"A.DNG": 100, "A.AAE": 950, "IMG_00002.JPG": 100})
        s.assertEqual((p.synced_photos, p.failed_photos, p.warnings), (2, 0, []))
        s.assertEqual((sm.get_stats(b.id)["total_synced"], sm.count_unique_records(b.id)), (2, 2))
        b.run()
        s.assertEqual(b.get, 0)
        s.assertEqual(base.pc.check_files(b.id)["checked"], 3)

    def test_photos_saved_earlier_and_missing_file(s):
        b = s.box([noted(photo(1, 100))], camera_settings=False)
        b.run()
        b.cfg["camera_settings"] = True
        b.run()
        s.assertEqual((b.get, len(files(b))), (1, 2))
        os.remove(path(b, "IMG_00001.AAE"))
        b.run()
        s.assertEqual((b.get, len(files(b))), (1, 2))

    def test_two_photos_with_the_same_name(s):
        photos = [noted(photo(1, 100, name="A.DNG"), 901), noted(photo(2, 100, name="A.HEIC"), 902)]
        for later in (False, True):
            b = s.box(photos, camera_settings=not later)
            b.run()
            b.cfg["camera_settings"] = True
            b.run()
            s.assertEqual(files(b), {"A.DNG": 100, "A.HEIC": 100, "A.AAE": 901, "A_1.AAE": 902})
            b.run()
            s.assertEqual(b.get, 0)

    def test_foreign_file_is_kept(s):
        b = s.box([noted(photo(1, 100))], camera_settings=False)
        b.run()
        with open(os.path.join(os.path.dirname(path(b, "IMG_00001.JPG")), "IMG_00001.AAE"), "w") as f:
            f.write("mine")
        b.cfg["camera_settings"] = True
        b.run()
        s.assertEqual(files(b)["IMG_00001.AAE"], 4)

    def test_album_edit_and_live_photo(s):
        p = edit(noted(photo(1, 100, name="A.HEIC", live=50)))
        b = Box(Svc(Album("All Photos", [p]), {"X": Album("X", [p])}), selected={"All Photos": True, "X": True},
                camera_settings=True, edited_photos=True, live_photos=True)
        b.run()
        s.assertEqual(files(b), {"A.HEIC": 100, "A.AAE": 950, "A.MOV": 50, "A_edited.JPG": 777})
        rows = [r["local_path"] for r in sm.all_rows(b.id) if r["record_id"].endswith("#aae")]
        s.assertEqual((len(rows), len({os.stat(r).st_ino for r in rows})), (2, 1))

    def test_no_xmp_space_or_shared_folder(s):
        p = noted(photo(1, 100, name="A.DNG"))
        p._asset["fields"]["isFavorite"] = {"value": 1}
        p._parse()
        b = s.box([p], xmp_sidecars=True)
        b.run()
        s.assertEqual(sorted(files(b)), ["A.AAE", "A.DNG", "A.DNG.xmp"])
        s.assertEqual([os.path.basename(f) for f in sm.space_files(b.id)], ["A.DNG"])
        root = "/r"
        rows = [{"record_id": r, "local_path": os.path.join(root, shared_people.SHARED_DIR, n)}
                for r, n in (("m", "A.DNG"), ("m#aae", "A.AAE"))]
        state = {"people": ["p"], "photos": {"a": ("m", 1, [0])}}
        links = shared_people._wanted(state, {"p": "Eve"}, ("From {0}", "New"), rows, root, 0)[0]
        s.assertEqual({os.path.basename(x) for x in links}, {"A.DNG"})


class ImmichTest(unittest.TestCase):
    def upload(s, keep_local):
        import immich_client
        sent = []

        class Client:
            def __init__(c, *a): pass
            def bulk_upload_check(c, items): return {}
            def upload(c, path, *a, **k):
                sent.append(os.path.basename(path))
                return "id%d" % len(sent), "created"
            def __getattr__(c, name): return lambda *a, **k: None

        b = Box(Svc(Album("All Photos", [noted(photo(1, 100, name="A.DNG"))])), camera_settings=True)
        settings = dict(cm.get_immich_settings(b.id), mode="upload", url="http://x", keep_local_copy=keep_local,
                        sync_albums=False, sync_favorites=False, sync_location=False, api_key_enc="x")
        with mock.patch.object(cm, "get_immich_settings", lambda a: settings), \
                mock.patch.object(cm, "decrypt_secret", lambda *a: "key"), \
                mock.patch.object(immich_client, "ImmichClient", Client):
            p = b.run()
        s.assertEqual((p.status, p.failed_photos, p.warnings), ("complete", 0, []))
        return sent, files(b)

    def test_not_uploaded(s):
        s.assertEqual(s.upload(True), (["A.DNG"], {"A.DNG": 100, "A.AAE": 950}))

    def test_not_saved_without_local_copies(s):
        s.assertEqual(s.upload(False), (["A.DNG"], {}))


class DeleteTest(free.Base):
    def photos(s):
        return [noted(free.photo(1), 950, free.checksum(950)), free.photo(2)]

    def test_does_not_count_while_switched_off(s):
        s.box(s.photos())
        s.assertEqual(s.scan()["count"], 2)

    def test_must_be_saved(s):
        s.box(s.photos())
        s.b.cfg["camera_settings"] = True  # no sync since then
        s.assertEqual((s.scan()["count"], s.scan()["kept"]), (1, {"not_saved": 1}))
        s.b.run()
        got = s.scan()
        s.assertEqual((got["count"], got["size"]), (2, 5001 + 5002 + 950))
        s.assertEqual((s.delete()["deleted"], s.svc.left), (2, []))
        s.assertTrue(s.path("IMG_0001.AAE"))

    def test_changed_or_switched_on_after_the_scan(s):
        s.box(s.photos(), camera_settings=True)
        s.scan()
        with open(s.path("IMG_0001.AAE"), "r+b") as f:
            f.write(b"x")  # same size
        got = s.delete()
        s.assertEqual((got["deleted"], got["kept"], s.svc.left), (1, {"not_saved": 1}, ["a1"]))
        s.box(s.photos())
        s.scan()
        s.b.cfg["camera_settings"] = True
        got = s.delete()
        s.assertEqual((got["deleted"], got["kept"], s.svc.left), (1, {"not_saved": 1}, ["a1"]))




if __name__ == "__main__":
    unittest.main()
