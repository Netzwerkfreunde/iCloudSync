"""
Tests of two changes taken over with 1.0.3 of the original project:

- The photo date is on a file before it appears in its folder. An app that
  indexes new files right away would otherwise keep the download time
  (Euphonique/iCloudSync#4).
- The ransomware check accepts lock files, .enc tables, images and text files
  with the extension of another format (Euphonique/iCloudSync#16).

Run with: python3.12 -m unittest discover -s ugreen/tests
"""
import os
import tempfile
import types
import unittest
from unittest import mock

import test_photo_checks as base  # first: it sets the paths of the app

import drive_guard
import heic_converter
import sync_engine as se
import sync_manifest as sm

DATE = 1700000000.0
DOWNLOAD_FILE = se._download_file  # before a Box replaces it


class DateBeforeRenameTest(unittest.TestCase):
    """What counts is the date at the moment of os.replace, not afterwards."""

    def setUp(self):
        self.dir = tempfile.mkdtemp(dir=base.TMP)
        self.seen = {}
        replace = os.replace

        def watched(src, dst, **kwargs):
            self.seen[os.path.basename(dst)] = os.stat(src).st_mtime
            return replace(src, dst, **kwargs)
        patch = mock.patch.object(os, "replace", watched)
        patch.start()
        self.addCleanup(patch.stop)

    def path(self, name, data=b""):
        path = os.path.join(self.dir, name)
        if data:
            with open(path, "wb") as f:
                f.write(data)
        return path

    def session(self):
        response = types.SimpleNamespace(status_code=200, raise_for_status=lambda: None,
                                         iter_content=lambda chunk_size: [b"photo"])
        return types.SimpleNamespace(get=lambda *a, **k: response)

    def test_download(self):
        self.assertTrue(DOWNLOAD_FILE("u", self.path("a.jpg"), self.dir, self.session(), mtime=DATE))
        self.assertEqual(self.seen["a.jpg"], DATE)

    def test_download_without_date(self):
        self.assertTrue(DOWNLOAD_FILE("u", self.path("a.jpg"), self.dir, self.session()))
        self.assertGreater(self.seen["a.jpg"], DATE)

    def test_converted_jpg(self):
        def convert(src, dst, quality):
            with open(dst, "wb") as f:
                f.write(b"jpg")
            return dst
        with mock.patch.object(heic_converter, "_BACKEND", "x"), \
                mock.patch.object(heic_converter, "_convert_cli", convert):
            out = heic_converter.convert_to_jpg(self.path("a.heic", b"heic"), mtime=DATE)
        self.assertEqual((out, self.seen["a.jpg"]), (self.path("a.jpg"), DATE))
        self.assertEqual(sorted(os.listdir(self.dir)), ["a.heic", "a.jpg"])

    def test_failed_conversion_leaves_nothing(self):
        def convert(src, dst, quality):
            with open(dst, "wb") as f:
                f.write(b"half")
        with mock.patch.object(heic_converter, "_BACKEND", "x"), \
                mock.patch.object(heic_converter, "_PILLOW_OK", False), \
                mock.patch.object(heic_converter, "_convert_cli", convert):
            self.assertIsNone(heic_converter.convert_to_jpg(self.path("a.heic", b"heic"), mtime=DATE))
        self.assertEqual(os.listdir(self.dir), ["a.heic"])

    def test_clone(self):
        """Files copied from another account, only in this port."""
        source, dest = self.path("a.jpg", b"photo"), self.path("b.jpg")
        photo = types.SimpleNamespace(checksum="c", size=5, created=DATE * 1000)
        with mock.patch.object(se.config_manager, "get_accounts", lambda: [{"id": "one"}]), \
                mock.patch.object(sm, "exists", lambda a: True), \
                mock.patch.object(sm, "paths_with_checksum", lambda a, c: [source]), \
                mock.patch.object(se.file_hash, "same_content", lambda *a: True), \
                mock.patch.object(se, "_no_clones", set()), \
                mock.patch.object(se.fcntl, "ioctl",
                                  lambda dst, request, src: os.write(dst, os.pread(src, 100, 0))):
            self.assertTrue(base.CLONE_SAVED("one", photo, dest, self.dir))
        self.assertEqual(self.seen["b.jpg"], DATE)

    def test_sync_passes_the_date(self):
        """Every kind of file a sync downloads gets the date of its photo."""
        box = base.Box(base.Svc(base.Album("All Photos", [base.photo(1, 100, live=50)])), live_photos=True)
        box.run()
        self.assertEqual(box.dates, {"IMG_00001.JPG": DATE + 1, "IMG_00001.MOV": DATE + 1})


class RansomwareCheckTest(unittest.TestCase):
    PNG = b"\x89PNG\r\n\x1a\n" + bytes(range(256)) * 8
    WEBP = b"RIFF\x00\x10\x00\x00WEBPVP8 " + bytes(range(256)) * 8
    ENCRYPTED = bytes((i * 167 + 13) % 256 for i in range(4096))

    def check(self, name, data):
        with tempfile.TemporaryDirectory(dir=base.TMP) as folder:
            path = os.path.join(folder, "x.part")
            with open(path, "wb") as f:
                f.write(data)
            return drive_guard.suspicious(path, name)

    def test_no_false_alarms(self):
        umlauts = "ä".encode() * 3000
        for name, data in (("yarn.lock", b"# yarn lockfile v1\n" * 200), ("empty.lock", b""),
                           ("cp1252.enc", b"# Encoding file: cp1252\nS\n003F 0 1\n"),
                           ("cut.lock", b"x" + umlauts), ("a.jpg", self.WEBP), ("b.jpg", self.PNG),
                           ("list.pdf", b"<?xml version='1.0'?>\n<plist/>\n")):
            with self.subTest(name=name):
                self.assertIsNone(self.check(name, data))

    def test_still_found(self):
        for name, data in (("report.lock", self.ENCRYPTED), ("report.enc", self.ENCRYPTED),
                           ("half.lock", b"text\n" * 500 + self.ENCRYPTED), ("a.jpg", self.ENCRYPTED),
                           ("a.pdf", self.ENCRYPTED), ("a.docx.locked", b"text"), ("a.wncry", b"")):
            with self.subTest(name=name):
                self.assertTrue(self.check(name, data))


if __name__ == "__main__":
    unittest.main()
