"""
Space Saver — lets files with the same content share their space on the drive.

Runs at the end of a photo sync if the account's option "save_space" is on.
Two kinds of copies are found without reading any file:

- photos another account of this app (or this one) has saved as well: they have
  the same checksum in the sync databases
- the copy Immich keeps of every photo uploaded to it, if the administrator has
  mounted Immich's folder (IMMICH_DIR, read-only is enough)

The work is done by the kernel (FIDEDUPERANGE, on Btrfs and XFS): it locks both
files, compares them byte for byte and shares only what is equal. Both stay
files of their own with their own name, date and rights. No file is deleted,
replaced or written, and it needs no root rights.

Only files of this account are changed to use the other file's space, so every
user decides about the own files only. The other file is just read.

What was done is remembered per file in the sync database, so a file is only
compared again if it was replaced or if there is a better file to share with.
"""
import collections
import errno
import fcntl
import logging
import os
import stat
import struct
import time

import config_manager
import path_guard
import sync_manifest

LOGGER = logging.getLogger("space_saver")

# Where docker-compose.yml mounts Immich's upload folder. Not below /volume,
# where it could be chosen as a target folder.
IMMICH_DIR = os.environ.get("ICS_IMMICH_DIR") or "/immich"
# The folders in it with the originals. Immich reports paths of its own
# container, so what comes before these names is not known here.
_IMMICH_FOLDERS = ("library", "upload")

# Instead of an album name while this runs; iCloudSync.js shows a text for it
PROGRESS = "@save_space"

FILE_SYSTEMS = ("btrfs", "xfs")
MAX_SECONDS = 1800   # per run, the next one goes on from there
MAX_MISSING = 20     # files in a row Immich names but the folder does not have
MIN_SIZE = 4096      # smaller files share nothing
CHUNK = 16 << 20     # what the kernel compares at once

_FIDEDUPERANGE = 0xC0189436
_FS_IOC_FIEMAP = 0xC020660B
_MAX_EXTENTS = 2000
# The file system, or this pair of folders, cannot do it
_UNSUPPORTED = (errno.EXDEV, errno.EOPNOTSUPP, errno.ENOTTY, errno.ENOSYS)


class Stopped(Exception):
    """The sync was stopped, or the time is up."""


class _Unsupported(Exception):
    """These two folders cannot share space."""


def supported(path):
    """Can files at `path` share space, judging by the file system?"""
    from sync_engine import _get_mount_info
    return bool(path) and _get_mount_info(path)[1] in FILE_SYSTEMS


def _extents(fd):
    """Where the file lies on the drive, None if unknown."""
    size = struct.calcsize("=QQQQQLLLL")
    buf = bytearray(struct.pack("=QQLLLL", 0, 2 ** 64 - 1, 1, 0, _MAX_EXTENTS, 0) + bytes(size * _MAX_EXTENTS))
    try:
        fcntl.ioctl(fd, _FS_IOC_FIEMAP, buf)
    except OSError:
        return None
    count = struct.unpack_from("=L", buf, 20)[0]
    if not count or count == _MAX_EXTENTS:
        return None
    return [struct.unpack_from("=QQQ", buf, 32 + size * i) for i in range(count)]


def _share(source, target, size, check):
    """Let the open file `target` use the space of `source`. Returns "shared",
    "already" or "different"; raises OSError."""
    where = _extents(source)
    if where and where == _extents(target):
        return "already"
    done = 0
    while done < size:
        check()
        length = min(CHUNK, size - done)
        # The kernel reads page by page to compare, which is slow on hard
        # disks. Read before in one go, the pages are then in memory.
        if os.pread(source, length, done) != os.pread(target, length, done):
            return "different"
        request = bytearray(struct.pack("=QQHHL", done, length, 1, 0, 0)
                            + struct.pack("=qQQiL", target, done, 0, 0, 0))
        fcntl.ioctl(source, _FIDEDUPERANGE, request)
        _, _, count, status, _ = struct.unpack_from("=qQQiL", request, 24)
        if status == 1:
            return "different"
        if status < 0:  # errors about the target are only reported here
            raise OSError(-status, os.strerror(-status))
        if not count:
            raise OSError(errno.EIO, "No progress")
        done += count
    return "shared"


def _open(root, path, mode=os.O_RDONLY):
    """The file at `path`, only if it is a real file inside `root`."""
    path_guard.check(root, path)
    fd = os.open(path, mode | os.O_NOFOLLOW | os.O_NONBLOCK)
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        os.close(fd)
        raise OSError(errno.EINVAL, "Not a file", path)
    return fd


def _immich_path(original):
    """Path below IMMICH_DIR of a file Immich reports. "" if it is not in the
    folders with the originals (external library), None if it is missing."""
    if not original:
        return None
    parts = original.split("/")
    starts = [i for i, part in enumerate(parts) if part in _IMMICH_FOLDERS]
    if not starts:
        return ""
    for i in starts:
        path = os.path.normpath(os.path.join(IMMICH_DIR, *parts[i:]))
        if path_guard.inside(IMMICH_DIR, path) and os.path.lexists(path):
            return path
    return None


class _Run:
    def __init__(self, account_id, root, client, stopped):
        self.account_id, self.root, self.client = account_id, root, client
        self.stopped = stopped
        self.end = time.monotonic() + MAX_SECONDS
        self.unsupported = set()  # folders this one cannot share space with
        self.missing = 0          # in a row, see MAX_MISSING
        self.count = collections.Counter()
        # Old kernels (DSM: 4.4) only change a file that is open for writing.
        # Otherwise it is only opened for reading: closing a file that was
        # open for writing makes photo apps look at it again.
        self.write = False

    def check(self):
        if self.stopped() or time.monotonic() > self.end:
            raise Stopped()

    def share(self, target, info, source_root, source):
        """True: they share their space. False: they never will.
        None: not now, for example because the source cannot be read."""
        try:
            fd = _open(source_root, source)
        except OSError as e:
            LOGGER.debug("Not readable: %s: %s", source, e)
            return None
        try:
            other = os.fstat(fd)
            if other.st_size != info.st_size:
                return False
            if (other.st_dev, other.st_ino) == (info.st_dev, info.st_ino):
                return True  # hard link
            result = self.kernel(fd, target, info.st_size)
        except OSError as e:
            if e.errno in _UNSUPPORTED:
                LOGGER.info("The files cannot share space with those in %s: %s", source_root, e)
                self.unsupported.add(source_root)
                raise _Unsupported()
            self.count["failed"] += 1
            LOGGER.debug("Could not share space with %s: %s", source, e)
            return False if e.errno in (errno.EINVAL, errno.EPERM) else None
        finally:
            os.close(fd)
        self.count[result] += 1
        if result == "shared":
            self.count["bytes"] += info.st_size
        return result != "different"

    def kernel(self, source, target, size):
        """_share, for old kernels with the target open for writing."""
        if not self.write:
            try:
                return _share(source, target, size, self.check)
            except OSError as e:
                if e.errno not in (errno.EINVAL, errno.EPERM):
                    raise
        # The same file, also if the path leads to another one by now
        target = os.open("/proc/self/fd/%d" % target, os.O_RDWR)
        try:
            result = _share(source, target, size, self.check)
            self.write = True
            return result
        finally:
            os.close(target)

    def immich(self, target, info, asset_id):
        """Share with Immich's copy. Returns the same as share()."""
        import immich_client
        try:
            original = self.client.original_path(asset_id)
        except immich_client.ImmichError as e:
            if e.kind == "not_found" or e.status == 400:
                return False  # deleted in Immich: it answers 400, not 404
            if e.kind != "server":  # not reachable, or the key is refused
                LOGGER.warning("Immich: the space of its copies cannot be shared now: %s", e)
                self.client = None
                return None
            return self.no_file()
        source = _immich_path(original)
        if source == "":
            return False
        try:
            shared = self.share(target, info, IMMICH_DIR, source) if source else None
        except _Unsupported:
            self.client = None
            return None
        if shared is None:  # Immich may be moving it to its final place
            return self.no_file()
        self.missing = 0
        return shared

    def no_file(self):
        self.missing += 1
        if self.missing >= MAX_MISSING:
            LOGGER.warning("Immich's files cannot be read in %s. Is the right folder mounted there, and may "
                           "PUID read it?", IMMICH_DIR)
            self.client = None

    def file(self, path, asset_id, others, done):
        """asset_id: of the copy in Immich, or None. others: [(name for the
        database, root, path)], best first. done: (inode, mtime, name) or None."""
        others = [o for o in others if o[1] not in self.unsupported]
        name = "immich:" + asset_id if asset_id and self.client else others[0][0] if others else None
        if name is None:
            return
        try:
            info = os.lstat(path)
            if info.st_size < MIN_SIZE or done == (info.st_ino, info.st_mtime_ns, name):
                return
            if done and done[:2] == (info.st_ino, info.st_mtime_ns) and done[2].startswith("immich:") \
                    and not name.startswith("immich:"):
                return  # Immich is only away for now
            target = _open(self.root, path)
        except OSError as e:
            LOGGER.debug("Not readable: %s: %s", path, e)
            return
        try:
            info = os.fstat(target)
            if name.startswith("immich:"):
                shared = self.immich(target, info, asset_id)
                if shared is None:
                    return
            else:
                shared = False
            results = []
            for _, root, other in () if shared else others:
                results.append(self.share(target, info, root, other))
                if results[-1]:
                    break
            if None in results and not results[-1]:
                return  # not remembered: try again at the next sync
        except _Unsupported:
            return  # not remembered: the folders may change
        finally:
            os.close(target)
        sync_manifest.space_mark(self.account_id, path, info.st_ino, info.st_mtime_ns, name)


def after_sync(account_id, target_dir, client=None, stopped=lambda: False):
    """client: ImmichClient if the photos are uploaded to Immich, else None."""
    if not supported(target_dir):
        LOGGER.info("No space can be saved: the file system of %s cannot do it", target_dir)
        return
    if client and not os.path.isdir(IMMICH_DIR):
        client = None
    files = sync_manifest.space_files(account_id)  # path -> (checksum, asset, done)
    copies = collections.defaultdict(list)  # checksum -> [(rank, path, name, root)]
    wanted = {f[0] for f in files.values()}
    for acc in config_manager.get_accounts():
        other = acc["id"]
        if other == account_id:
            rows, root = files, target_dir
        elif sync_manifest.exists(other):
            rows, root = sync_manifest.space_files(other), config_manager.get_sync_config(other).get("target_dir")
        else:
            continue
        for path, (checksum, _, done) in rows.items():
            if root and checksum in wanted:
                # Files that already share with Immich first: following them
                # leaves one copy on the drive. The star makes files that
                # were done before follow, too.
                at_immich = other != account_id and bool(done) and done[2].startswith("immich:")
                copies[checksum].append(((other == account_id, not at_immich), path,
                                         path + "*" * at_immich, root))
    run = _Run(account_id, target_dir, client, stopped)
    ended = ""
    try:
        for path, (checksum, asset_id, done) in sorted(files.items()):
            run.check()
            others = [(name, root, p) for _, p, name, root in sorted(copies[checksum]) if p != path]
            run.file(path, asset_id, others, done)
    except Stopped:
        ended = ", not finished, the next sync goes on"
    count = run.count
    if count["shared"] or count["failed"] or ended:
        LOGGER.info("Save space: %d file(s) with %.1f GB now share their space, %d did already, "
                    "%d different, %d failed%s", count["shared"], count["bytes"] / 1e9, count["already"],
                    count["different"], count["failed"], ended)
