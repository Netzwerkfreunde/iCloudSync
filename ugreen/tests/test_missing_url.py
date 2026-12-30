"""
Test of the log line for a photo Apple gives no download link and no name for.

Run with: python3.12 -m unittest discover -s ugreen/tests
"""

import unittest

from test_photo_checks import Album, Box, Svc, photo


class MissingUrlTest(unittest.TestCase):
    def test_log_names_the_record(self):
        bad = photo(1)
        bad.filename = ""
        del bad._master["fields"]["resOriginalRes"]["value"]["downloadURL"]
        b = Box(Svc(Album("All Photos", [bad])))
        with self.assertLogs(level="WARNING") as log:
            b.run()
        self.assertIn("No download URL for (no name) (record r1, taken 2023-11-14)", "\n".join(log.output))
