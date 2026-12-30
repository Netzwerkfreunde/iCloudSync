"""
Tests for the JPG files missing next to HEIC files saved by earlier syncs.

Uses the made-up iCloud account of test_photo_checks and a made-up converter.
"""
import os
import unittest
from unittest import mock

import test_photo_checks as base
from test_photo_checks import Album, Box, Svc, photo, sm

import heic_catchup
import heic_converter


def names(b):
    return sorted(os.path.relpath(os.path.join(d, f), b.dir) for d, _, fs in os.walk(b.dir) for f in fs)


def jpgs(b):
    return [n for n in names(b) if n.endswith(".jpg")]


class CatchUpTest(unittest.TestCase):
    def setUp(self):
        self.works, self.calls = False, []

        def convert(path, quality=85, mtime=None):
            self.calls.append(os.path.basename(path))
            if not self.works:
                return None
            jpg = os.path.splitext(path)[0] + ".jpg"
            with open(jpg, "w") as f:
                f.write("jpg")
            os.utime(jpg, (mtime, mtime))
            return jpg

        for p in (mock.patch.object(heic_converter, "can_convert", lambda: True),
                  mock.patch.object(heic_converter, "has_more_images", lambda path: False),
                  mock.patch.object(heic_converter, "convert_to_jpg", convert)):
            p.start()
            self.addCleanup(p.stop)

    def box(self, *photos, albums=False, **cfg):
        photos = photos or (photo(1, 100, name="A.HEIC"),)
        if albums:
            cfg["selected"] = {"All Photos": True, "X": True}
        cfg.setdefault("formats", "both")
        return Box(Svc(Album("All Photos", list(photos)),
                       {"X": Album("X", list(photos))} if albums else None), **cfg)

    def test_made_without_a_download(self):
        for formats in ("both", "jpg_only"):
            with self.subTest(formats):
                self.works = False
                b = self.box(formats=formats)
                self.assertEqual(b.run().warnings, ["1 HEIC->JPG conversion(s) failed"])  # once, not twice
                self.assertEqual(jpgs(b), [])
                self.works = True
                self.assertEqual(b.run().warnings, [])
                found = names(b)
                self.assertEqual((b.get, [os.path.basename(n) for n in found]), (0, ["A.HEIC", "A.jpg"]))
                dates = {int(os.stat(os.path.join(b.dir, n)).st_mtime) for n in found}
                self.assertEqual(dates, {1700000001})
                self.calls.clear()
                b.run()
                self.assertEqual((self.calls, b.get, names(b)), ([], 0, found))

    def test_format_original(self):
        b = self.box(formats="original")
        b.run()
        self.works = True
        b.run()
        self.assertEqual((self.calls, jpgs(b)), ([], []))
        b.cfg["formats"] = "both"  # chosen later
        b.run()
        self.assertEqual(len(jpgs(b)), 1)

    def test_gives_up_until_an_update(self):
        b = self.box()
        b.run()
        self.calls.clear()
        for _ in range(5):
            b.run()
        self.assertEqual(len(self.calls), heic_catchup.MAX_ATTEMPTS)
        self.works = True
        with mock.patch.object(heic_catchup, "_version", lambda: ["new"]):
            b.run()
        self.assertEqual(len(jpgs(b)), 1)

    def test_one_jpg_for_a_photo_in_albums(self):
        b = self.box(albums=True)
        b.run()
        self.works = True
        b.run()
        self.assertEqual(len(jpgs(b)), 1)
        self.assertTrue(jpgs(b)[0].startswith("Photostream"))
        b.run()
        self.assertEqual(len(jpgs(b)), 1)

    def test_name_taken(self):
        b = self.box()
        b.run()
        heic = base.path_of(b, "A.HEIC")
        for name in ("A.jpg", "A.JPG"):
            other = os.path.join(os.path.dirname(heic), name)
            with open(other, "w") as f:
                f.write("mine")
            self.works = True
            self.calls.clear()
            b.run()
            with open(other) as f:
                self.assertEqual((self.calls, f.read()), ([], "mine"))
            os.remove(other)

    def test_not_through_links(self):
        b = self.box()
        b.run()
        heic = base.path_of(b, "A.HEIC")
        outside = os.path.join(base.TMP, "outside-%s.HEIC" % b.id)
        os.rename(heic, outside)
        os.symlink(outside, heic)
        self.works = True
        self.calls.clear()
        heic_catchup.after_sync(b.id, b.dir, 85, float("inf"))
        self.assertEqual(self.calls, [])

    def test_stop_time_and_space(self):
        b = self.box(*[photo(i, 100, name="A%d.HEIC" % i) for i in range(3)])
        b.run()
        self.works = True
        self.calls.clear()
        run = lambda stopped=lambda: False: heic_catchup.after_sync(b.id, b.dir, 85, float("inf"), stopped)
        # In a container the test folder has only 64 MB
        reserve = mock.patch.object(heic_catchup.photo_space, "SPACE_RESERVE", 0)
        reserve.start()
        self.addCleanup(reserve.stop)
        run(lambda: True)
        with mock.patch.object(heic_catchup, "MAX_SECONDS", -1):
            run()
        with mock.patch.object(heic_catchup.photo_space, "SPACE_RESERVE", float("inf")):
            run()
        self.assertEqual(self.calls, [])
        run(lambda: len(self.calls) == 2)
        self.assertEqual(len(jpgs(b)), 2)
        run()
        self.assertEqual((len(jpgs(b)), len(self.calls)), (3, 3))

    def test_sign_of_life(self):
        """After 10 minutes without one the sync would count as crashed."""
        b = self.box(*[photo(i, 100, name="A%d.HEIC" % i) for i in range(3)])
        b.run()
        self.works = True
        seen = []
        real = heic_catchup._convert

        def convert(*a):
            seen.append(a)
            return real(*a)

        saved = []
        throttled = base.se.SyncProgress.save_throttled
        with mock.patch.object(heic_catchup, "_convert", convert), \
                mock.patch.object(base.se.SyncProgress, "save_throttled",
                                  lambda p, *a, **k: (saved.append(len(seen)), throttled(p, *a, **k))[1]):
            b.run()
        self.assertEqual(len(seen), 3)
        self.assertLessEqual({1, 2}, set(saved))  # between the files

    def test_leftovers(self):
        b = self.box()
        self.works = True
        b.run()
        folder = os.path.dirname(base.path_of(b, "A.HEIC"))
        ours = [".A.jpg.icloudsync-tmp.jpg", ".A.jpg.icloudsync-tmp-2.jpg"]
        others = ["A-1.jpg", ".A.jpg", ".hidden.icloudsync-tmp", "A.jpg.icloudsync-tmp.jpg", ".A.jpg.icloudsync-tmp-x.jpg"]
        for n in ours + others:
            with open(os.path.join(folder, n), "w") as f:
                f.write("x")
            os.utime(os.path.join(folder, n), (1, 1))  # an old date alone says nothing
        b.run()
        self.assertLessEqual(set(ours + others), set(os.listdir(folder)))
        with mock.patch.object(heic_catchup, "LEFTOVER_AGE", -1):
            b.run()
        self.assertEqual(set(os.listdir(folder)), set(others) | {"A.HEIC", "A.jpg"})


if __name__ == "__main__":
    unittest.main()
