"""
HEIC Catch-up — makes the JPG files that are missing next to saved HEIC files.

The sync converts a HEIC right after its download. If that failed, or if JPG
was only chosen later, nothing tried again: the photo counts as synced. This
runs at the end of a photo sync if the account wants JPG files.

It only ever adds JPG files. The HEIC stays, also with "JPG only": the photo may
no longer be in iCloud, and then it is the only original. A name that is taken
is left alone.

It also removes unfinished files of the converter (see heic_converter): they
have a hidden name nothing else uses, and stay behind if a sync is killed.
"""
import json
import logging
import os
import re
import stat
import time

import config_manager
import heic_converter
import path_guard
import photo_space
import sync_manifest

LOGGER = logging.getLogger("heic_catchup")

# Instead of an album name while this runs; iCloudSync.js shows a text for it
PROGRESS = "@convert_heic"

MAX_SECONDS = 1800   # per run, the next one goes on from there
MAX_ATTEMPTS = 3     # per file, until the app or the converter changes
STATE_FILE = "heic_catchup.json"

# ".IMG_1.jpg.icloudsync-tmp.jpg", "-2" for one of several images
_LEFTOVER = re.compile(r"\..+\.jpg\.icloudsync-tmp(-\d+)?\.jpg", re.DOTALL)
LEFTOVER_AGE = 86400  # younger ones may belong to another account's sync


def after_sync(account_id, target_dir, quality, since, stopped=lambda: False):
    """Returns the names of the HEIC files that could not be converted.

    since: start of the sync. What it saved itself was just tried.
    """
    rows = sync_manifest.all_rows(account_id)
    folders = _Folders(target_dir)
    for folder in sorted({os.path.dirname(r["local_path"]) for r in rows}):
        folders.remove_leftovers(folder)
    if not heic_converter.can_convert():
        return []
    missing = _missing(rows, folders, since)
    attempts = _load_attempts(account_id)
    todo = [path for path in missing if attempts.get(path, 0) < MAX_ATTEMPTS]
    if len(todo) < len(missing):
        LOGGER.info("%d HEIC file(s) are not tried again until the next update: %d attempts failed",
                    len(missing) - len(todo), MAX_ATTEMPTS)
    # Forget files that are gone or have their JPG by now
    attempts = {path: n for path, n in attempts.items() if path in missing}
    failed, done, end = [], 0, time.monotonic() + MAX_SECONDS
    ended = ""
    for path in todo:
        if stopped() or time.monotonic() > end:
            ended = ", not finished, the next sync goes on"
            break
        space = os.statvfs(target_dir)
        if space.f_bavail * space.f_frsize < photo_space.SPACE_RESERVE:
            ended = ", not finished, too little free space"
            break
        if _convert(target_dir, path, quality):
            done += 1
            attempts.pop(path, None)
        else:
            failed.append(os.path.basename(path))
            attempts[path] = attempts.get(path, 0) + 1
    _save_attempts(account_id, attempts)
    if todo:
        LOGGER.info("HEIC files without JPG: %d converted, %d failed%s", done, len(failed), ended)
    return failed


def _convert(target_dir, path, quality):
    jpg = os.path.splitext(path)[0] + ".jpg"
    try:
        path_guard.check(target_dir, path)
        if os.path.lexists(jpg):
            return True  # appeared in the meantime, not ours to replace
        # The HEIC has the date of the photo
        return bool(heic_converter.convert_to_jpg(path, quality=quality, mtime=os.stat(path).st_mtime))
    except OSError as e:
        LOGGER.warning("%s could not be converted: %s", path, e)
        return False


class _Folders:
    """Names in the folders of the synced files, each folder read once."""

    def __init__(self, root):
        self.root, self._names = root, {}

    def names(self, folder):
        """Lower case: for Windows and Mac, a.JPG is in the way of a.jpg."""
        if folder not in self._names:
            try:
                path_guard.check_parent(self.root, os.path.join(folder, "x"))
                self._names[folder] = {n.lower() for n in os.listdir(folder)}
            except OSError:
                self._names[folder] = set()
        return self._names[folder]

    def remove_leftovers(self, folder):
        if not any(".icloudsync-tmp" in n for n in self.names(folder)):
            return
        for name in os.listdir(folder):
            path = os.path.join(folder, name)
            try:
                info = os.lstat(path)
                # Not the date of the file, that can be the one of the photo
                if (_LEFTOVER.fullmatch(name) and not stat.S_ISDIR(info.st_mode)
                        and time.time() - info.st_ctime > LEFTOVER_AGE):
                    os.remove(path)
                    LOGGER.info("Removed an unfinished file of the converter: %s", path)
            except OSError as e:
                LOGGER.warning("Could not remove %s: %s", path, e)


def _missing(rows, folders, since):
    """Paths of the HEIC files without a JPG, in a stable order.

    The sync links a photo into its albums without converting it again, so
    one JPG next to any link of the file is enough. If there is none, it goes
    next to the one outside the album folders.
    """
    saved = {r["local_path"].lower() for r in rows}
    links = {}  # (device, inode) -> paths
    for path in sorted({r["local_path"] for r in rows if heic_converter.is_heic(r["local_path"])}):
        if not path_guard.inside(folders.root, path):
            continue  # recorded in a former target folder
        try:
            info = os.lstat(path)
        except OSError:
            continue
        if stat.S_ISREG(info.st_mode) and info.st_size and info.st_ctime < since:
            links.setdefault((info.st_dev, info.st_ino), []).append(path)
    albums = os.path.join(folders.root, "Albums") + os.sep
    found = []
    for paths in links.values():
        free = []
        for path in paths:
            jpg = os.path.splitext(path)[0] + ".jpg"
            if os.path.basename(jpg).lower() not in folders.names(os.path.dirname(jpg)):
                free.append(path)
            elif jpg.lower() not in saved:
                break  # its JPG; one in the database is a photo of its own
        else:
            if free:
                found.append(min(free, key=lambda p: (p.startswith(albums), p)))
            else:
                LOGGER.debug("No JPG for %s: another photo has the name", paths[0])
    return found


# --- failed attempts ----------------------------------------------------------

def _version():
    """Changes with every update of the app or the converter: then files that
    could not be converted are worth another try."""
    version = []
    for path in (heic_converter.__file__, heic_converter.backend_info()["binary"]):
        try:
            info = os.stat(path)
            version.append([info.st_size, info.st_mtime_ns])
        except (OSError, TypeError):
            version.append(None)
    return version


def _path(account_id):
    return os.path.join(config_manager.get_account_dir(account_id), STATE_FILE)


def _load_attempts(account_id):
    """{path: number of failed attempts}"""
    try:
        with open(_path(account_id)) as f:
            state = json.load(f)
        return dict(state["failed"]) if state["version"] == _version() else {}
    except (OSError, ValueError, KeyError, TypeError):
        return {}


def _save_attempts(account_id, attempts):
    if attempts or os.path.exists(_path(account_id)):
        config_manager.atomic_write_json(_path(account_id), {"version": _version(), "failed": attempts})
