"""
Tests of files that share their space on the drive.

RealTest asks the kernel. It needs a folder on Btrfs: the one in ICS_BTRFS, or
the folder of this repository; otherwise it is skipped.
"""

import errno, fcntl, os, shutil, tempfile, unittest
from unittest import mock

import test_photo_checks as base
from test_photo_checks import Album, Box, Svc, cm, photo, se, sm
import immich_client, space_saver as sp

HERE = os.environ.get("ICS_BTRFS") or os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
BTRFS = sp.supported(HERE) and os.access(HERE, os.W_OK)


class Immich:
    def __init__(s, paths):
        s.paths, s.asked = paths, []

    def original_path(s, asset):
        s.asked.append(asset)
        path = s.paths.get(asset)
        if isinstance(path, Exception):
            raise path
        return path


class Case(unittest.TestCase):
    def setUp(s):
        s.tmp = tempfile.mkdtemp(dir=s.where())
        s.addCleanup(shutil.rmtree, s.tmp)
        s.immich = os.path.join(s.tmp, "immich")
        os.makedirs(os.path.join(s.immich, "library"))
        s.roots = {}
        for p in (mock.patch.object(sp, "IMMICH_DIR", s.immich),
                  mock.patch.object(sp, "supported", lambda path: True),
                  mock.patch.object(cm, "get_accounts", lambda: [{"id": a} for a in s.roots]),
                  mock.patch.object(cm, "get_sync_config", lambda a: {"target_dir": s.roots[a]})):
            p.start()
            s.addCleanup(p.stop)

    def account(s):
        Box.n += 1
        a = "acc%05d" % Box.n
        s.roots[a] = os.path.join(s.tmp, a)
        os.mkdir(s.roots[a])
        return a

    def write(s, path, data):
        with open(path, "wb") as f:
            f.write(data)
            os.fsync(f.fileno())
        return path

    def save(s, a, name, data, checksum="c", record=None, asset=None):
        path = s.write(os.path.join(s.roots[a], name), data)
        record = record or name
        sm.mark_synced(a, record, "All Photos", name, path, checksum, len(data))
        if asset:
            sm.immich_mark(a, record, "uploaded", asset_id=asset, icloud_checksum=checksum)
        return path

    def run_for(s, a, client=None, stopped=lambda: False):
        sp.after_sync(a, s.roots[a], client, stopped)


class LogicTest(Case):
    """The kernel is replaced: what is compared with what, and how often."""
    where = staticmethod(lambda: base.TMP)

    def setUp(s):
        super().setUp()
        s.calls, s.result = [], "shared"

        def share(source, target, size, check):
            check()
            s.calls.append(tuple(os.path.relpath(os.readlink("/proc/self/fd/%d" % f), s.tmp)
                                 for f in (source, target)))
            if isinstance(s.result, Exception):
                raise s.result
            return s.result
        p = mock.patch.object(sp, "_share", share)
        p.start()
        s.addCleanup(p.stop)
        s.data = os.urandom(5000)

    def take(s):
        calls, s.calls = s.calls, []
        return calls

    def test_other_account_once(s):
        a, b = s.account(), s.account()
        s.save(a, "1", s.data)
        path = s.save(b, "2", s.data)
        s.save(b, "3", s.data, checksum="other")
        s.run_for(b)
        s.assertEqual(s.take(), [(a + "/1", b + "/2")])
        s.run_for(b)
        s.assertEqual(s.take(), [])
        os.remove(path)
        s.write(path + "n", s.data)
        os.rename(path + "n", path)
        os.utime(path, (1, 1))
        s.run_for(b)
        s.assertEqual(len(s.take()), 1)

    def test_same_account_and_hard_links(s):
        a = s.account()
        one = s.save(a, "1", s.data)
        os.link(one, os.path.join(s.roots[a], "2"))
        sm.mark_synced(a, "r", "Album", "2", os.path.join(s.roots[a], "2"), "c", 5000)
        s.run_for(a)
        s.assertEqual(s.take(), [])
        s.save(a, "3", s.data)
        s.run_for(a)
        s.assertEqual(s.take(), [(a + "/1", a + "/3")])

    def test_size_and_small(s):
        a, b = s.account(), s.account()
        s.save(a, "1", s.data + b"x")
        s.save(b, "1", s.data)
        s.save(a, "2", b"small", checksum="s")
        s.save(b, "2", b"small", checksum="s")
        s.run_for(b)
        s.assertEqual(s.take(), [])

    def test_links_are_not_followed(s):
        a, b = s.account(), s.account()
        secret = s.write(os.path.join(s.tmp, "secret"), s.data)
        path = s.save(a, "1", s.data)
        s.save(b, "1", s.data)
        os.remove(path)
        os.symlink(secret, path)
        s.run_for(b)
        s.run_for(a)
        s.assertEqual(s.take(), [])

    def test_immich(s):
        a, b = s.account(), s.account()
        s.save(a, "1", s.data, asset="x")
        s.save(b, "1", s.data)
        s.run_for(b)
        s.assertEqual(s.take(), [(a + "/1", b + "/1")])
        s.write(os.path.join(s.immich, "library", "p"), s.data)
        for start in ("/data/", "/usr/src/app/upload/", "upload/"):
            s.assertEqual(sp._immich_path(start + "library/p"), os.path.join(s.immich, "library", "p"))
        client = Immich({"x": "/usr/src/app/upload/library/p"})
        s.run_for(a, client)
        s.assertEqual(s.take(), [("immich/library/p", a + "/1")])
        s.run_for(a, client)
        s.run_for(a)  # Immich is away: stays with its copy
        s.assertEqual((s.take(), client.asked), ([], ["x"]))
        s.run_for(b)  # follows the other account to Immich's copy
        s.run_for(b)
        s.assertEqual(s.take(), [(a + "/1", b + "/1")])

    def test_immich_paths(s):
        s.write(os.path.join(s.tmp, "secret"), s.data)
        os.symlink(s.tmp, os.path.join(s.immich, "library", "out"))
        for path in ("library/../../secret", "/data/library/out/secret", "/data/library/none"):
            s.assertIsNone(sp._immich_path(path))
        for path in ("", None):
            s.assertIsNone(sp._immich_path(path))
        s.assertEqual(sp._immich_path("/mnt/photos/1.jpg"), "")

    def test_immich_file_missing(s):
        a = s.account()
        for i in range(30):
            s.save(a, "%02d" % i, s.data, checksum="c%d" % i, asset="x%d" % i)
        client = Immich({"x%d" % i: "/data/upload/%d" % i for i in range(30)})
        s.run_for(a, client)
        s.assertEqual(len(client.asked), sp.MAX_MISSING)
        s.write(os.path.join(s.immich, "library", "0"), s.data)
        client.paths["x0"] = "/data/library/0"
        s.run_for(a, client)
        s.assertEqual(s.take(), [("immich/library/0", a + "/00")])

    def test_immich_errors(s):
        a, b = s.account(), s.account()
        for n in "12":
            s.save(a, n, s.data, checksum=n)
            s.save(b, n, s.data, checksum=n, asset="x" + n)
        gone = Immich({"x1": immich_client.ImmichError("not_found", ""), "x2": "/mnt/external"})
        s.run_for(b, gone)
        s.assertEqual(len(s.take()), 2)
        s.run_for(b, gone)
        s.assertEqual(len(gone.asked), 2)
        c = s.account()
        for n in "12":
            s.save(c, n, s.data, checksum=n, asset="x" + n)
        away = Immich({"x1": immich_client.ImmichError("connection", "")})
        s.run_for(c, away)
        s.assertEqual((away.asked, len(s.take())), (["x1"], 1))

    def test_immich_deleted(s):
        """Immich answers 400 for a deleted photo; the others still count."""
        a = s.account()
        n = sp.MAX_MISSING + 5
        paths = {}
        for i in range(n):
            s.save(a, "%02d" % i, s.data, checksum="c%d" % i, asset="x%d" % i)
            paths["x%d" % i] = immich_client.ImmichError("server", "", 400)
        s.write(os.path.join(s.immich, "library", "p"), s.data)
        paths["x%d" % (n - 1)] = "/data/library/p"
        client = Immich(paths)
        s.run_for(a, client)
        s.assertEqual(s.take(), [("immich/library/p", a + "/%02d" % (n - 1))])
        s.run_for(a, client)
        s.assertEqual(len(client.asked), n)

    def test_immich_not_remembered(s):
        """No path, a server error or a file that cannot be read: again."""
        a = s.account()
        s.save(a, "1", s.data, asset="x")
        copy = s.write(os.path.join(s.immich, "library", "p"), s.data)
        client = Immich({"x": ""})
        s.run_for(a, client)
        client.paths["x"] = immich_client.ImmichError("server", "", 500)
        s.run_for(a, client)
        client.paths["x"] = "/data/library/p"
        real = sp._open

        def refused(root, path):
            if path == copy:
                raise PermissionError(errno.EACCES, "")
            return real(root, path)
        with mock.patch.object(sp, "_open", refused):
            s.run_for(a, client)
        s.assertEqual(s.take(), [])
        s.run_for(a, client)
        s.assertEqual(len(s.take()), 1)

    def test_error_not_remembered(s):
        a, b = s.account(), s.account()
        s.save(a, "1", s.data)
        s.save(b, "1", s.data)
        # EPERM: also tried with the file open for writing, then remembered
        for error, again in ((errno.EIO, 1), (errno.EPERM, 2), (errno.EPERM, 0)):
            s.result = OSError(error, "")
            s.run_for(b)
            s.assertEqual(len(s.take()), again)

    def test_old_kernel(s):
        """Kernel 4.4 wants the target open for writing."""
        a, b = s.account(), s.account()
        for n in "12":
            s.save(a, n, s.data, checksum=n)
            s.save(b, n, s.data, checksum=n)
        modes = []

        def share(source, target, size, check):
            modes.append(fcntl.fcntl(target, fcntl.F_GETFL) & os.O_ACCMODE)
            if modes[-1] != os.O_RDWR:
                raise OSError(errno.EINVAL, "")
            return "shared"
        with mock.patch.object(sp, "_share", share):
            s.run_for(b)
        s.assertEqual(modes, [os.O_RDONLY, os.O_RDWR, os.O_RDWR])

    def test_unsupported(s):
        a, b = s.account(), s.account()
        for n in "123":
            s.save(a, n, s.data, checksum=n)
            s.save(b, n, s.data, checksum=n)
        s.result = OSError(errno.EXDEV, "")
        s.run_for(b)
        s.assertEqual(len(s.take()), 1)
        s.result = "shared"
        s.run_for(b)
        s.assertEqual(len(s.take()), 3)

    def test_stop_goes_on(s):
        a, b = s.account(), s.account()
        for n in "123":
            s.save(a, n, s.data, checksum=n)
            s.save(b, n, s.data, checksum=n)
        s.run_for(b, stopped=lambda: len(s.calls) >= 2)
        s.assertEqual(len(s.take()), 2)
        s.run_for(b)
        s.assertEqual(len(s.take()), 1)

    def test_time_limit(s):
        a, b = s.account(), s.account()
        s.save(a, "1", s.data)
        s.save(b, "1", s.data)
        with mock.patch.object(sp, "MAX_SECONDS", -1):
            s.run_for(b)
        s.assertEqual(s.take(), [])


class SyncTest(unittest.TestCase):
    def test_option(s):
        calls = []
        with mock.patch.object(sp, "after_sync", lambda *a: calls.append(a[:3])):
            b = Box(Svc(Album("All Photos", [photo(1)])))
            b.run()
            s.assertEqual(calls, [])
            b.cfg["save_space"] = True
            b.run()
            s.assertEqual(calls, [(b.id, b.dir, None)])
        with mock.patch.object(sp, "after_sync", side_effect=RuntimeError):
            s.assertEqual(b.run().status, "complete")

    def test_mount_with_blank(s):
        with mock.patch("builtins.open", mock.mock_open(
                read_data="/dev/a / ext4 rw 0 0\n/dev/b /volume1/My\\040Cloud btrfs rw 0 0\n")):
            s.assertEqual(se._get_mount_info("/volume1/My Cloud/x")[1], "btrfs")

    def test_file_system(s):
        with mock.patch.object(se, "_get_mount_info", lambda p: ("/", "ext4", "")):
            s.assertFalse(sp.supported("/volume1/x"))
        with mock.patch.object(se, "_get_mount_info", lambda p: ("/", "btrfs", "")):
            s.assertTrue(sp.supported("/volume1/x"))
            s.assertFalse(sp.supported(""))


@unittest.skipUnless(BTRFS, "needs a folder on Btrfs")
class RealTest(Case):
    where = staticmethod(lambda: HERE)

    def extents(s, path):
        with open(path, "rb") as f:
            return sp._extents(f.fileno())

    def test_share(s):
        a, b = s.account(), s.account()
        data = os.urandom((20 << 20) + 77)  # more than one chunk
        one, two = s.save(a, "1", data), s.save(b, "1", data)
        os.chmod(one, 0o444)
        os.utime(two, (1000, 1000))
        before = os.stat(two)
        s.assertNotEqual(s.extents(one), s.extents(two))
        s.run_for(b)
        os.sync()
        s.assertEqual(s.extents(one), s.extents(two))
        after = os.stat(two)
        s.assertEqual((before.st_ino, before.st_mtime_ns, before.st_ctime_ns, before.st_mode),
                      (after.st_ino, after.st_mtime_ns, after.st_ctime_ns, after.st_mode))
        with open(two, "rb") as f:
            s.assertEqual(f.read(), data)
        with open(one, "rb") as x, open(two, "rb") as y:
            s.assertEqual(sp._share(x.fileno(), y.fileno(), len(data), lambda: None), "already")
        with open(two, "r+b") as f:
            f.write(b"changed")
        with open(one, "rb") as f:
            s.assertEqual(f.read(), data)

    def test_different(s):
        a, b = s.account(), s.account()
        data = os.urandom(300000)
        one, two = s.save(a, "1", data), s.save(b, "1", data[:-1] + bytes([data[-1] ^ 1]))
        s.run_for(b)
        with open(one, "rb") as x, open(two, "rb") as y:
            s.assertEqual(sp._share(x.fileno(), y.fileno(), len(data), lambda: None), "different")
            s.assertNotEqual(x.read(), y.read())

    def test_immich(s):
        a = s.account()
        data = os.urandom(300000)
        copy, mine = s.write(os.path.join(s.immich, "library", "p"), data), s.save(a, "1", data, asset="x")
        s.run_for(a, Immich({"x": "/data/library/p"}))
        os.sync()
        s.assertEqual(s.extents(copy), s.extents(mine))


if __name__ == "__main__":
    unittest.main()
