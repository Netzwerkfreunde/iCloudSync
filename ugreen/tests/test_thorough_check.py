"""
Tests of the thorough file check: content compared with Apple's checksum.

Uses the made-up iCloud account of test_photo_checks.
"""
import base64
import hashlib
import os
import types
import unittest
from unittest import mock

import test_photo_checks as base
from test_photo_checks import MB, Album, Box, Svc, photo, sm

import file_hash
pc = base.pc


def real(p):
    """The photo with the checksum Apple would give for its zeros."""
    digest = hashlib.sha1(file_hash._PREFIX + bytes(p.size)).digest()
    p._master["fields"]["resOriginalRes"]["value"]["fileChecksum"] = base64.b64encode(b"\1" + digest).decode()
    p.checksum = p._master["fields"]["resOriginalRes"]["value"]["fileChecksum"]
    return p


def box(n=4, albums=False, **cfg):
    photos = [real(photo(i, size=MB + i)) for i in range(n)]
    if albums:
        cfg["selected"] = {"All Photos": True, "A": True}
    b = Box(Svc(Album("All Photos", photos), {"A": Album("A", photos)} if albums else None), **cfg)
    b.run()
    return b


def damage(path):
    """Other content, same size."""
    with open(path, "r+b") as f:
        f.seek(1000)
        f.write(b"x")


def numbers(result):
    return {k: result[k] for k in ("missing", "empty", "size", "content", "unreadable", "unverified") if result[k]}


class ThoroughCheckTest(unittest.TestCase):
    def test_damaged_file_is_only_found_by_the_thorough_check(self):
        b = box()
        self.assertEqual(numbers(pc.check_files(b.id, True)), {})
        path = base.path_of(b, "IMG_00002.JPG")
        damage(path)
        self.assertEqual(numbers(pc.check_files(b.id)), {})
        with self.assertLogs("photo_check", "WARNING") as log:
            r = pc.check_files(b.id, True)
        self.assertEqual((r["status"], r["checked"], numbers(r)), ("done", 4, {"content": 1}))
        self.assertIn(path, log.output[0])

    def test_advice_moved_file_is_downloaded_again(self):
        b = box(albums=True)
        paths = [r["local_path"] for r in sm.all_rows(b.id) if r["filename"] == "IMG_00002.JPG"]
        damage(paths[0])
        self.assertEqual(numbers(pc.check_files(b.id, True)), {"content": 2})
        for path in paths:  # with a copy left behind, that one stays damaged
            os.remove(path)
        b.run()
        self.assertEqual(numbers(pc.check_files(b.id, True)), {})

    def test_hard_links_are_read_once(self):
        b = box(albums=True)
        with mock.patch.object(file_hash, "file_digest", side_effect=file_hash.file_digest) as read:
            r = pc.check_files(b.id, True)
        self.assertEqual((r["checked"], read.call_count, numbers(r)), (8, 4, {}))

    def test_read_error(self):
        b = box()
        bad = base.path_of(b, "IMG_00001.JPG")
        digest = file_hash.file_digest

        def read(path, *a):
            if path == bad:
                raise OSError(5, "Input/output error")
            return digest(path, *a)

        with mock.patch.object(file_hash, "file_digest", read):
            r = pc.check_files(b.id, True)
        self.assertEqual((r["status"], numbers(r)), ("done", {"unreadable": 1}))

    def test_other_checksum_and_converted_photo(self):
        b = box()
        rows = sm.all_rows(b.id)
        jpg = os.path.join(b.dir, "X.jpg")
        with open(jpg, "w") as f:
            f.write("jpg")
        sm.mark_synced(b.id, "h", "All Photos", "X.HEIC", jpg, checksum=rows[0]["checksum"], size=5 * MB)
        sm.mark_synced(b.id, rows[1]["record_id"], "All Photos", rows[1]["filename"], rows[1]["local_path"],
                       checksum="other kind", size=rows[1]["size"])
        self.assertEqual(numbers(pc.check_files(b.id, True)), {"unverified": 2})

    def test_link_out_of_the_target_folder_is_not_read(self):
        b = box()
        path = base.path_of(b, "IMG_00001.JPG")
        outside = os.path.join(base.TMP, "outside-%s" % b.id)
        os.rename(path, outside)
        os.symlink(outside, path)
        with mock.patch.object(file_hash, "file_digest", side_effect=file_hash.file_digest) as read:
            r = pc.check_files(b.id, True)
        self.assertEqual((numbers(r), read.call_count), ({"unverified": 1}, 3))

    def test_file_replaced_by_a_sync_meanwhile(self):
        b = box()
        row = next(r for r in sm.all_rows(b.id) if r["filename"] == "IMG_00000.JPG")
        new = b"new version"
        checksum = base64.b64encode(b"\1" + hashlib.sha1(file_hash._PREFIX + new).digest()).decode()
        look = pc._FileCheck._look

        def replaced_first(check, r):
            if r == row:
                with open(row["local_path"], "wb") as f:
                    f.write(new)
                result = look(check, r)  # new file, old record
                sm.mark_synced(b.id, row["record_id"], row["album"], row["filename"], row["local_path"],
                               checksum=checksum, size=len(new))
                return result
            return look(check, r)

        with mock.patch.object(pc._FileCheck, "_look", replaced_first):
            self.assertEqual(numbers(pc.check_files(b.id, True)), {})

    def test_stop(self):
        b = box()
        damage(base.path_of(b, "IMG_00000.JPG"))
        clock = [0]

        def now():
            clock[0] += 1
            if clock[0] == 12:
                pc.request_stop(b.id)
            return clock[0]

        pc.mark_started(b.id, True)
        with mock.patch.object(pc, "time", types.SimpleNamespace(time=now, sleep=lambda s: None)):
            r = pc.check_files(b.id, True)
        self.assertEqual(r["status"], "stopped")
        self.assertLess(r["checked"], 4)
        self.assertEqual(numbers(r), {"content": 1})  # found before the stop
        pc.mark_started(b.id, True)  # the next start removes the request
        self.assertEqual(pc.check_files(b.id, True)["checked"], 4)

    def test_no_target_folder(self):
        b = box()
        b.cfg["target_dir"] = os.path.join(b.dir, "not mounted")
        self.assertEqual(pc.check_files(b.id, True)["status"], "error")

    def test_handler(self):
        b = box()
        from handlers import check

        def call(**kw):
            values = dict(kw, account_id=b.id)
            return check.handle(types.SimpleNamespace(getvalue=lambda n, d=None: values.get(n, d)))

        os.makedirs(os.path.join(base.cm.PKG_VAR, "logs"), exist_ok=True)
        with mock.patch.object(check.subprocess, "Popen") as popen:
            r = call(action="start", thorough="true")
        self.assertTrue(r["data"]["thorough"])
        self.assertEqual(popen.call_args[0][0][-2:], [b.id, "thorough"])
        self.assertTrue(call(action="stop")["success"])
        self.assertTrue(os.path.exists(pc._path(b.id, pc.STOP_FILE)))
        pc._save(b.id, {"status": "never"})
        with mock.patch.object(check.subprocess, "Popen") as popen:
            call(action="start")
        self.assertEqual(popen.call_args[0][0][-1], b.id)


if __name__ == "__main__":
    unittest.main()
