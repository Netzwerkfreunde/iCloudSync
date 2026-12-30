"""
Tests of the free space check after an option for more files per photo
(second file of RAW+JPEG pairs, Live Photo videos, edited versions) was
switched on for photos that are already saved.

Uses the made-up iCloud account of test_photo_checks.
"""
import unittest
from unittest import mock

import test_photo_checks as base
from test_edited_photos import edit
from test_photo_checks import GB, MB, Album, Box, Svc, photo, photo_space
from test_photo_reliability import pair


def need(b):
    """Bytes the check expects, with the plan of a sync of the library."""
    album = b.svc.full_library
    return photo_space.estimate(b.id, b.svc, [("All Photos", "photostream", "", album.photo_count, 0)],
                                b.cfg, b.dir, "Shared")


def box(photos, **cfg):
    b = Box(Svc(Album("All Photos", photos)), **cfg)
    b.run()
    return b


class ExtrasTest(unittest.TestCase):
    def test_warning_after_switching_pairs_on(self):
        b = box([pair(photo(i), 30 * MB) for i in range(100)])
        self.assertEqual(need(b), 0)
        b.cfg["raw_pairs"] = True
        self.assertEqual(need(b), 3000 * MB)
        b.free = 3 * GB
        warnings = []
        b.onfile = lambda url: warnings.append(list(base.se.SyncProgress.load(b.id).warnings or []))
        p = b.run()
        self.assertIn("2.9 GB", warnings[0][0])
        self.assertEqual((b.get, p.warnings), (100, []))
        self.assertEqual(need(b), 0)

    def test_only_what_is_missing(self):
        """Half of the second files are there from an interrupted sync."""
        photos = [pair(photo(i), 30 * MB) for i in range(100)]
        b = box(photos)
        b.cfg["raw_pairs"] = True
        b.fail = {"https://x/pr%d" % i for i in range(50)}
        b.run()
        self.assertEqual(need(b), 1500 * MB)

    def test_all_kinds(self):
        b = box([photo(1, live=5 * MB), edit(photo(2), size=7 * MB), pair(photo(3), 9 * MB), photo(4)])
        b.cfg.update(live_photos=True)
        self.assertEqual(need(b), 5 * MB)
        b.cfg.update(edited_photos=True, raw_pairs=True)
        self.assertEqual(need(b), 21 * MB)

    def test_groups_in_a_big_library(self):
        """10 % of the photos are pairs, all taken in one place of the list."""
        b = box([pair(photo(i), 30 * MB) if 2000 <= i < 2400 else photo(i) for i in range(4000)])
        b.cfg["raw_pairs"] = True
        self.assertAlmostEqual(need(b) / (400 * 30 * MB), 1, delta=0.5)

    def test_new_photos_of_a_known_library(self):
        """Their average comes from saved files, which have no second one yet."""
        b = box([pair(photo(i), 30 * MB) for i in range(600)])
        album = b.svc.full_library
        album.p = album.p + [pair(photo(i), 30 * MB) for i in range(600, 700)]
        album.photo_count = 700
        b.cfg["raw_pairs"] = True
        self.assertEqual(need(b), 100 * 10 * MB + 700 * 30 * MB)

    def test_list_is_only_asked_once(self):
        b = box([photo(i) for i in range(20)])
        b.cfg["raw_pairs"] = True
        with mock.patch.object(photo_space, "_missing_extras", wraps=photo_space._missing_extras) as ask:
            b.run()
            b.run()
            self.assertEqual(ask.call_count, 1)
            b.cfg["live_photos"] = True
            b.run()
            self.assertEqual((ask.call_count, ask.call_args[0][3]), (2, ["live_photos"]))

    def test_list_that_can_only_be_read_from_the_start(self):
        photos = [pair(photo(i), 30 * MB) for i in range(300)]
        b = box(photos)
        b.cfg["raw_pairs"] = True
        album, offsets = b.svc.full_library, []
        read = album.photos
        album.sequential = True
        album.photos = lambda limit, offset, direction: offsets.append(offset) or read(limit, offset, direction)
        self.assertEqual((need(b), offsets), (9000 * MB, [0]))


if __name__ == "__main__":
    unittest.main()
