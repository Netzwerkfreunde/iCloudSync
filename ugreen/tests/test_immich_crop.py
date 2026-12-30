"""
Tests of the crop of the iPhone camera in Immich (camera_crop, sync_engine).

A made-up library with .AAE files is synced into a made-up Immich.
"""

import json, os, plistlib, unittest, zlib
from unittest import mock

from test_camera_settings import noted
from test_photo_checks import Album, Box, Svc, cm, messages, photo, se, sm

import camera_crop as cc, immich_client as ic

WIDE = (0, 378, 4032, 2268)


def aae(crop=WIDE, packed=True, **settings):
    adjustments = [] if crop is None else [{"identifier": "Crop", "enabled": settings.pop("enabled", True), "settings": dict(
        dict(zip(("xOrigin", "yOrigin", "width", "height"), crop), straightenAngle=0, pitch=0, yaw=0), **settings)}]
    data = json.dumps({"adjustments": [{"identifier": "Effect", "settings": {}}] + adjustments}).encode()
    if packed:
        c = zlib.compressobj(wbits=-15)
        data = c.compress(data) + c.flush()
    return plistlib.dumps({"adjustmentData": data})


class FileTest(unittest.TestCase):
    def read(s, content):
        p = os.path.join(Box(Svc(Album("All Photos", []))).dir, "a.AAE")
        with open(p, "wb") as f:
            f.write(content)
        return cc.read(p)

    def test_read(s):
        s.assertEqual(s.read(aae()), WIDE)
        s.assertEqual(s.read(aae(packed=False)), WIDE)
        for bad in (aae(None), aae(enabled=False), aae(straightenAngle=1.5), aae(pitch=2), b"", b"x" * 900, plistlib.dumps([1]),
                    plistlib.dumps({"adjustmentData": b"[]"})):
            s.assertIsNone(s.read(bad))
        with s.assertRaises(OSError):
            cc.read("/none")

    def test_place(s):
        """The values of real photos."""
        area = lambda *a: (lambda r: r and tuple(r[k] for k in ("x", "y", "width", "height")))(cc.for_immich(*a))
        s.assertEqual(area(WIDE, 4032, 3024, "1"), (0, 378, 4032, 2268))
        s.assertEqual(area(WIDE, 4032, 3024, 3), (0, 378, 4032, 2268))
        s.assertEqual(area(WIDE, 3024, 4032, "6"), (378, 0, 2268, 4032))
        s.assertEqual(area(WIDE, 3024, 4032, 8), (378, 0, 2268, 4032))
        s.assertEqual(area((1008, 0, 6048, 6048), 6048, 8064, "6"), (0, 1008, 6048, 6048))
        s.assertEqual(area((0, 290, 3088, 1737), 2316, 3088, "6"), (289, 0, 1737, 3088))
        s.assertEqual(area(WIDE, 4032, 3024, None), (0, 378, 4032, 2268))
        # Cut off already, not in the middle, too big
        for bad in ((WIDE, 4032, 2268, "1"), ((0, 0, 4032, 2268), 4032, 3024, "1"), (WIDE, 2016, 1512, "1"), (WIDE, 3024, 4032, "1")):
            s.assertIsNone(area(*bad), bad)


class Immich:
    """edits: {asset: area}. trouble: {file name: error of the crop}."""

    def __init__(s, **details):
        s.assets, s.edits, s.asked, s.trouble, s.details = {}, {}, 0, {}, details

    def client(s, *a):
        class Client:
            def bulk_upload_check(c, items): return {}

            def upload(c, path, *a, **k):
                n = os.path.basename(path)
                s.assets[n] = dict({"id": n, "type": "IMAGE", "width": 4032, "height": 3024, "isEdited": False,
                                    "exifInfo": {"fileSizeInByte": 1, "orientation": "1"}}, **s.details)
                return n, "created"

            def asset(c, i):
                s.asked += 1
                return s.assets[i]

            def crop(c, i, area):
                if i in s.trouble:
                    raise s.trouble[i]
                s.edits[i] = area
                s.assets[i]["isEdited"] = True

            def __getattr__(c, name): return lambda *a, **k: None
        return Client()


class CropTest(unittest.TestCase):
    def box(s, n=1, **cfg):
        photos = [noted(photo(i, 100, name="P%d.DNG" % i)) for i in range(1, n + 1)]
        return Box(Svc(Album("All Photos", photos + [photo(90, 100)])), **dict({"camera_settings": True}, **cfg))

    def run_(s, b, immich, content=None, on=True):
        settings = dict(cm.get_immich_settings(b.id), mode="upload", url="http://x", api_key_enc="x", sync_crop=on,
                        sync_albums=False, sync_favorites=False, sync_location=False)
        real = se._ImmichUploader.finish

        def finish(u):
            for r in sm.all_rows(b.id):
                if r["record_id"].endswith("#aae"):
                    with open(r["local_path"], "wb") as f:
                        f.write(content or aae())
            real(u)
        with mock.patch.object(cm, "get_immich_settings", lambda a: settings), \
                mock.patch.object(cm, "decrypt_secret", lambda *a: "key"), \
                mock.patch.object(se._ImmichUploader, "finish", finish), \
                mock.patch.object(ic, "ImmichClient", immich.client):
            return b.run()

    def test_off_by_default(s):
        s.assertIs(cm.get_immich_settings("none")["sync_crop"], False)
        b, i = s.box(), Immich()
        s.run_(b, i, on=False)
        s.assertEqual((i.edits, i.asked), ({}, 0))

    def test_once(s):
        b, i = s.box(2), Immich()
        p = s.run_(b, i)
        area = {"x": 0, "y": 378, "width": 4032, "height": 2268}
        s.assertEqual((i.edits, p.warnings), ({"P1.DNG": area, "P2.DNG": area}, []))
        s.assertEqual(cm.get_immich_state(b.id)["cropped"], 2)
        # Undone in Immich: stays undone
        i.edits.clear()
        i.assets["P1.DNG"]["isEdited"] = False
        s.run_(b, i)
        s.assertEqual((i.edits, i.asked), ({}, 2))

    def test_switched_on_later(s):
        b, i = s.box(), Immich()
        s.run_(b, i, on=False)
        s.run_(b, i)
        s.assertEqual(list(i.edits), ["P1.DNG"])

    def test_left_alone(s):
        for details in ({"isEdited": True}, {"livePhotoVideoId": "v"}, {"type": "VIDEO"}, {"height": 2268}):
            b, i = s.box(), Immich(**details)
            s.assertEqual(s.run_(b, i).warnings, [])
            s.run_(b, i)
            s.assertEqual((i.edits, i.asked), ({}, 1), details)
        b, i = s.box(), Immich()
        s.run_(b, i, aae(None))
        s.assertEqual((i.edits, i.asked), ({}, 0))

    def test_not_read_by_immich_yet(s):
        b, i = s.box(), Immich(width=None)
        s.run_(b, i)
        s.assertEqual(i.edits, {})
        i.assets["P1.DNG"]["width"] = 4032
        s.run_(b, i)
        s.assertEqual(list(i.edits), ["P1.DNG"])

    def test_old_immich(s):
        b, i = s.box(2), Immich()
        real, i.client = i.client, lambda *a: real()
        with mock.patch.dict(i.details, {}, clear=True):
            s.run_(b, i, on=False)
        for a in i.assets.values():
            del a["isEdited"]
        s.assertEqual((s.run_(b, i).warnings, i.asked), ([], 1))

    def test_limit(s):
        b, i = s.box(3), Immich()
        with mock.patch.object(se._ImmichUploader, "_MAX_CROPS", 2):
            s.run_(b, i)
            s.assertEqual(sorted(i.edits), ["P2.DNG", "P3.DNG"])  # newest first
            s.run_(b, i)
        s.assertEqual(len(i.edits), 3)

    def test_errors(s):
        # Refused for this photo: not again. The others go on
        b, i = s.box(3), Immich()
        i.trouble = {"P2.DNG": ic.ImmichError("server", "no", 400)}
        s.assertEqual(s.run_(b, i).warnings, [])
        s.assertEqual(sorted(i.edits), ["P1.DNG", "P3.DNG"])
        i.trouble = {}
        s.run_(b, i)
        s.assertEqual(len(i.edits), 2)
        # One server error is no reason to stop, and is tried again
        b, i = s.box(3), Immich()
        i.trouble = {"P3.DNG": ic.ImmichError("server", "no", 500)}
        s.assertEqual((s.run_(b, i).warnings, sorted(i.edits)), ([], ["P1.DNG", "P2.DNG"]))
        i.trouble = {}
        s.run_(b, i)
        s.assertEqual(len(i.edits), 3)
        # No permission: told, the upload counts as done
        b, i = s.box(3), Immich()
        i.trouble = {"P%d.DNG" % n: ic.ImmichError("permission", "no right") for n in (1, 2, 3)}
        p = s.run_(b, i)
        s.assertEqual((p.status, i.asked), ("complete", 1))
        s.assertEqual([messages.classify(w) for w in p.warnings], [("immich_crop", ["no right"])])
        s.assertEqual(cm.get_immich_state(b.id)["upload_error"], "")

    def test_permission_is_checked(s):
        with mock.patch.object(ic, "ImmichClient") as c:
            c().server_version.return_value = ("3.0.0", 3)
            c().me.return_value = {}
            c().api_key_permissions.return_value = list(ic.MODE_PERMISSIONS["upload"])
            s.assertEqual(ic.check("u", "k", "upload")["warnings"], [])
            s.assertEqual(ic.check("u", "k", "upload", True)["warnings"], ["API key lacks permission: asset.edit.create"])


if __name__ == "__main__":
    unittest.main()
