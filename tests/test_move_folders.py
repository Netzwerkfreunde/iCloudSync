"""
Tests of the folders left behind when the photos move to a new target folder.

Run with: python3.8 -m unittest discover -s tests -v
"""

import os, tempfile, unittest

import photo_account as base
from photo_account import Album, Box, Svc, photo

import move_engine


class MoveFoldersTest(unittest.TestCase):
    def move(s, *others):
        """Two photos moved to a new folder; others: further files in the old one."""
        b = Box(Svc(Album("All Photos", [photo(1, 9), photo(2, 9)])))
        b.run()
        for name in others:
            open(os.path.join(b.dir, name), "w").close()
        new = tempfile.mkdtemp(dir=base.TMP)
        p = move_engine.run_move(b.id, b.dir, new)
        s.assertEqual((p.status, p.moved_files, p.failed_files), ("complete", 2, 0))
        return b.dir

    def test_old_target_folder_stays(s):
        """It can be a shared folder; only the folders in it are removed."""
        s.assertEqual(os.listdir(s.move()), [])

    def test_other_files_stay(s):
        s.assertEqual(os.listdir(s.move("note.txt")), ["note.txt"])


if __name__ == "__main__":
    unittest.main()
