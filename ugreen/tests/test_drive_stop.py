"""
Tests of stopping an iCloud Drive download with many queued files.

The downloads are made up; no network and no Apple account needed.
"""

import concurrent.futures, os, shutil, tempfile, time, unittest
from unittest import mock

import test_photo_checks  # noqa: F401 -- sets up the paths and the config folder
import drive_engine as de

FILES = 300


class Drive:
    def __init__(s, content):
        s.content, s.loaded = content, 0

    def download_urls(s, items):
        return {it["docwsid"]: "https://x/" + it["docwsid"] for it in items}

    def download(s, item, part, should_stop, on_bytes, url):
        if should_stop():
            raise de.DownloadStopped()
        time.sleep(0.002)
        with open(part, "wb") as f:
            f.write(s.content)
        s.loaded += 1


class StopTest(unittest.TestCase):
    def setUp(s):
        s.target = tempfile.mkdtemp()
        s.addCleanup(shutil.rmtree, s.target, True)
        s.cancels = cancels = []

        class Pool(concurrent.futures.ThreadPoolExecutor):
            """Counts the cancel() calls."""
            def submit(self, *args):
                fut = super().submit(*args)
                cancel = fut.cancel
                fut.cancel = lambda: (cancels.append(1), cancel())[1]
                return fut

        for p in (mock.patch.object(de, "ThreadPoolExecutor", Pool),
                  mock.patch.object(de.notifier, "notify"),
                  mock.patch.object(de._DriveSync, "_space_ok", return_value=True)):
            p.start()
            s.addCleanup(p.stop)

    def sync(s, content, stop=lambda sync: False):
        manifest = de.DriveManifest("drivestop")
        s.addCleanup(manifest.close)
        manifest.set("ransom_hold", None)
        sync = de._DriveSync("drivestop", Drive(content), manifest, s.target, {"parallel": 2},
                             de.DriveProgress("drivestop"))
        sync.progress.save = lambda: None

        def install(part, item, parent, name, rel, keep_old=False):
            os.rename(part, os.path.join(s.target, name))
        sync._install = install
        with mock.patch.object(de, "should_stop", lambda account_id: stop(sync)):
            sync._download_all([({"docwsid": "d%d" % i, "etag": "e", "size": len(content)}, "root",
                                 "f%d.jpg" % i, "f%d.jpg" % i, None) for i in range(FILES)])
        return sync

    def test_all_files_without_a_stop(s):
        sync = s.sync(b"\xff\xd8\xff" + b"x" * 50)
        s.assertEqual((sync.progress.files_done, sync.progress.failed), (FILES, 0))
        s.assertEqual(s.cancels, [])

    def test_stop_button_cancels_each_file_once(s):
        sync = s.sync(b"\xff\xd8\xff" + b"x" * 50, lambda sync: sync.progress.files_done >= 5)
        s.assertEqual(len(s.cancels), FILES)
        s.assertLess(sync.drive.loaded, FILES)
        s.assertEqual(sync.progress.failed, 0)

    def test_ransomware_check_cancels_each_file_once(s):
        sync = s.sync(b"\x00" * 50)
        s.assertTrue(sync.m.get("ransom_hold"))
        s.assertEqual(len(s.cancels), FILES)
        s.assertLess(sync.drive.loaded, FILES)
        s.assertEqual(sync.progress.files_done, 0)


if __name__ == "__main__":
    unittest.main()
