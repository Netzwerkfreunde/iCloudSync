"""
Files next to a photo that are there but not in the sync database, e.g. after
it was reset: taken over without a download if they are what iCloud has (#52 of
the original project).
"""

import os, unittest
from unittest import mock

from test_edited_photos import edit, files, path
from test_photo_checks import Album, Box, Svc, photo, se, sm
from test_photo_reliability import pair


def same_size(root, path, checksum, size):
    """The made-up files have no real checksums."""
    return os.path.isfile(path) and not os.path.islink(path) and os.path.getsize(path) == size


class AdoptExtrasTest(unittest.TestCase):
    def setUp(s):
        patch = mock.patch.object(se.file_hash, "same_content", side_effect=same_size)
        patch.start()
        s.addCleanup(patch.stop)

    def reset(s, **cfg):
        """Synced once, then the database is gone."""
        b = Box(Svc(Album("All Photos", [edit(pair(photo(1, 100, name="A.HEIC", live=50)))])),
                edited_photos=True, raw_pairs=True, live_photos=True, **cfg)
        b.run()
        rows = sorted((r["record_id"], r["local_path"]) for r in sm.all_rows(b.id))
        s.assertEqual(len(rows), 4)
        sm.clear_all(b.id)
        return b, rows

    def test_all_files_are_taken_over(s):
        for conflict in ("skip", "rename", "overwrite"):
            b, rows = s.reset()
            b.cfg["conflict"] = conflict
            before = files(b)
            for _ in range(2):
                p = b.run()
                s.assertEqual((b.get, p.failed_photos, p.warnings), (0, 0, []), conflict)
                s.assertEqual(files(b), before)
                s.assertEqual(sorted((r["record_id"], r["local_path"]) for r in sm.all_rows(b.id)), rows)

    def test_a_different_file_is_left_alone(s):
        b, rows = s.reset()
        with open(path(b, "A_edited.JPG"), "wb") as f:
            f.write(b"mine")
        b.run()
        s.assertEqual((b.get, files(b)["A_edited.JPG"]), (0, 4))
        s.assertEqual(len(sm.all_rows(b.id)), 3)


if __name__ == "__main__":
    unittest.main()
