"""
Photo Check — is everything from iCloud on the NAS, and are the files intact?

Two parts, both only report and never change a file:

  RunCheck     after a complete sync: compares what Apple listed with what
               was saved, photo by photo, and the length of the list with
               the number of photos Apple reports
  check_files  on request: compares every synced file with the size iCloud
               gave for it
"""
import fcntl
import json
import logging
import os
import time

import config_manager
import sync_manifest

LOGGER = logging.getLogger("photo_check")

MISSING = "%d of %d photos are missing on the NAS: %s"
NAME_TAKEN = "%d photo(s) not saved, a different file with the same name exists: %s"
LIST_SHORT = "Apple reports %d photos in %s, but listed only %d"

# Apple's count and its list differ slightly even when nothing is missing.
# The count of the Shared Library also includes hidden and deleted photos.
TOLERANCE = 0.01
TOLERANCE_SHARED = 0.05
TOLERANCE_MIN = 5

RESULT_FILE = "photo_check.json"
LOCK_FILE = ".check.lock"
LISTED_FILE = ".photos_listed.json"  # what iCloud contained in the last complete run
MAX_LOGGED = 200
START_GRACE = 15  # seconds a new process may take until it holds the lock


# --- after a sync -------------------------------------------------------------

class _Album:
    """What Apple listed for one album in this run."""

    def __init__(self, name, folder_key, count, title=None):
        self.name, self.folder_key, self.count = name, folder_key, count or 0
        self.title = title or name  # name is an id for a Shared Album
        self.listed = {}  # record_id -> filename
        self.partial = False  # more photos in it than those Apple counts and lists
        self.unlisted = None  # function: photos of the album not in the list, see RunCheck._recount
        self.entries = set()  # a photo posted twice to a Shared Album counts twice
        self.taken = {}   # record_id -> path of the file that is in the way
        self.present = set()  # there already, but not saved by the sync
        self._names = {}      # directory -> {lowercase name: name}

    def add(self, photo):
        self.listed[photo.id] = photo.filename
        self.entries.add((photo._asset or {}).get("recordName") or photo.id)

    def add_expunged(self, photo):
        """In Apple's list, but deleted for good: nothing that could be missing."""
        self.entries.add((photo._asset or {}).get("recordName") or photo.id)

    def _find(self, path):
        """The file at path or one whose name differs only in case."""
        folder, name = os.path.split(path)
        if folder not in self._names:
            try:
                self._names[folder] = {n.lower(): n for n in os.listdir(folder)}
            except OSError:
                self._names[folder] = {}
        if os.path.lexists(path):
            return path
        found = self._names[folder].get(name.lower())
        return os.path.join(folder, found) if found else None

    def name_taken(self, photo, path):
        """Not saved because of an existing file (see _resolve_conflict). The
        same size means the photo is there already, e.g. copied by another
        program."""
        base = os.path.splitext(path)[0]
        there = self._find(path)
        if there:
            try:
                same = not photo.size or os.stat(there).st_size == photo.size
            except OSError:
                same = False
        else:
            # A JPG converted from the HEIC: its size says nothing. Only the
            # video of a Live Photo in the way: the photo itself is missing.
            there = self._find(base + ".jpg")
            same = bool(there)
            there = there or self._find(base + ".MOV") or path
        if same:
            self.present.add(photo.id)
        else:
            self.taken[photo.id] = there

    @property
    def shared(self):
        return self.folder_key.startswith("shared_library")

    @property
    def short(self):
        """True if Apple's list was clearly shorter than its count."""
        allowed = max(TOLERANCE_MIN, self.count * (TOLERANCE_SHARED if self.shared else TOLERANCE))
        return self.count - len(self.entries) > allowed

    @property
    def label(self):
        return "Shared Library" if self.folder_key == "shared_library" else self.title


class RunCheck:
    def __init__(self, account_id):
        self.account_id = account_id
        self.albums = []
        self.missing = 0  # photos not on the NAS, known after finish()

    def album(self, name, folder_key, count, title=None):
        self.albums.append(_Album(name, folder_key, count, title))
        return self.albums[-1]

    @property
    def any_short(self):
        return any(a.short or a.partial for a in self.albums)

    def finish(self, progress):
        """Call after a complete run. Never raises."""
        try:
            self._recount()
            self._save_listed()
            warnings = self._warnings()
            progress.missing_photos = self.missing
        except Exception:
            LOGGER.warning("Completeness check not possible", exc_info=True)
            return
        if warnings:
            progress.warnings = (progress.warnings or []) + warnings

    def _recount(self):
        """Apple's count of a personal album still includes many photos that
        were moved to the Shared Library or deleted. If the list looks too
        short, ask which photos of the album are really not in it."""
        for a in self.albums:
            if a.short and a.unlisted:
                number = a.unlisted(a.entries)
                if number is not None:
                    LOGGER.info("%s: Apple's count is %d, %d photo(s) of the album are not in the list",
                                a.label, a.count, number)
                    a.count = len(a.entries) + number

    def _save_listed(self):
        """For check_files: a file that is gone here and in iCloud is not
        missing. None: the list was not complete, so nobody knows."""
        listed = {}
        for a in self.albums:
            # Both libraries use the album key "All Photos" in the manifest
            if a.short or a.partial or listed.get(a.name, ()) is None:
                listed[a.name] = None
            else:
                listed[a.name] = listed.get(a.name, []) + list(a.listed)
        config_manager.atomic_write_json(_path(self.account_id, LISTED_FILE), listed)

    def _warnings(self):
        out = []
        missing, taken, seen = {}, {}, set()  # by record: an album photo is also in the library
        missing_in, taken_in = [], []
        for a in self.albums:
            saved = sync_manifest.get_synced_ids(self.account_id, a.name)
            gone = {r: n for r, n in a.listed.items()
                    if r not in saved and r not in a.taken and r not in a.present}
            blocked = {r: p for r, p in a.taken.items() if r not in saved}
            seen.update(a.listed)
            if gone:
                missing.update(gone)
                missing_in.append(a.label)
                LOGGER.warning("%s: %d photo(s) not on the NAS: %s", a.label, len(gone), _some(gone.values()))
            if blocked:
                taken.update(blocked)
                taken_in.append(a.label)
                LOGGER.warning("%s: %d photo(s) not saved, a different file has the name: %s",
                               a.label, len(blocked), _some(blocked.values()))
            LOGGER.info("%s: Apple reports %d photos and listed %d", a.label, a.count, len(a.entries))
            if a.short:
                out.append(LIST_SHORT % (a.count, a.label, len(a.entries)))
                LOGGER.warning(out[-1])
        if taken:
            out.insert(0, NAME_TAKEN % (len(taken), _names(taken_in)))
        self.missing = len(missing)
        if missing:
            out.insert(0, MISSING % (len(missing), len(seen), _names(missing_in)))
        if not out:
            LOGGER.info("All %d photos listed by Apple are on the NAS", len(seen))
        return out


def _some(names):
    names = list(names)
    return ", ".join(names[:20]) + (" …" if len(names) > 20 else "")


def _names(labels):
    return ", ".join(labels[:5]) + (" …" if len(labels) > 5 else "")


# --- on request ---------------------------------------------------------------

def _path(account_id, name):
    return os.path.join(config_manager.get_account_dir(account_id), name)


def _save(account_id, state):
    config_manager.atomic_write_json(_path(account_id, RESULT_FILE), state)


def _running(account_id):
    try:
        with open(_path(account_id, LOCK_FILE)) as f:
            fcntl.flock(f, fcntl.LOCK_SH | fcntl.LOCK_NB)
        return False
    except FileNotFoundError:
        return False
    except OSError:
        return True


def load(account_id):
    """Result of the last check, or the state of the running one."""
    try:
        with open(_path(account_id, RESULT_FILE)) as f:
            state = json.load(f)
    except (OSError, ValueError):
        return {"status": "never"}
    if (state.get("status") == "running" and time.time() - state.get("started_at", 0) > START_GRACE
            and not _running(account_id)):
        state["status"] = "error"  # crashed or killed
    return state


def mark_started(account_id):
    _save(account_id, {"status": "running", "started_at": int(time.time()), "checked": 0, "total": 0})


def _converted(rows):
    """Records saved as JPG instead of HEIC: iCloud's size does not apply,
    neither to the file itself nor to links to it in album folders."""
    return {r["record_id"] for r in rows
            if os.path.splitext(r["filename"] or "")[1].lower()
            != os.path.splitext(r["local_path"] or "")[1].lower()}


def _load_listed(account_id):
    try:
        with open(_path(account_id, LISTED_FILE)) as f:
            return {album: None if ids is None else set(ids) for album, ids in json.load(f).items()}
    except (OSError, ValueError, AttributeError):
        return None


def _still_wanted(row, listed):
    """False if the last complete sync did not find the photo in iCloud any
    more or its album is not selected: no sync will download it again."""
    if listed is None:
        return True
    ids = listed.get(row["album"], ())
    return ids is None or sync_manifest.photo_id(row["record_id"]) in ids


def check_files(account_id):
    """Compare every synced file with the database. Returns the result."""
    with open(_path(account_id, LOCK_FILE), "w") as lock:
        for _attempt in range(20):
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                time.sleep(0.1)  # a status request looks at the lock for a moment
        else:
            return load(account_id)
        state = {"status": "running", "started_at": int(time.time()),
                 "checked": 0, "total": 0, "missing": 0, "empty": 0, "size": 0, "gone": 0}
        try:
            _check_rows(account_id, state)
            state["status"] = "done"
        except Exception:
            LOGGER.exception("File check failed")
            state["status"] = "error"
        state["finished_at"] = int(time.time())
        _save(account_id, state)
    return state


def _check_rows(account_id, state):
    rows = sync_manifest.all_rows(account_id)
    state["total"] = len(rows)
    _save(account_id, state)
    immich = config_manager.get_immich_settings(account_id)
    uploaded = (sync_manifest.immich_done(account_id)
                if immich["mode"] == "upload" and not immich.get("keep_local_copy", True) else {})
    converted = _converted(rows)
    listed = _load_listed(account_id)
    jpg_only = config_manager.get_sync_config(account_id).get("formats") == "jpg_only"
    logged, last = 0, time.time()
    for row in rows:
        path, record_id = row["local_path"], row["record_id"]
        problem = None
        try:
            size = os.stat(path).st_size
        except (FileNotFoundError, NotADirectoryError):
            if record_id not in uploaded:  # else deleted here after the upload
                problem = "missing" if _still_wanted(row, listed) else "gone"
        else:
            if size == 0:
                problem = "empty"
            elif (row["size"] and size != row["size"] and record_id not in converted
                  and not (jpg_only and path.lower().endswith(".jpg"))):
                problem = "size"
        state["checked"] += 1
        if problem:
            state[problem] += 1
            if problem != "gone" and logged < MAX_LOGGED:
                logged += 1
                LOGGER.warning("File check: %s: %s", {
                    "missing": "missing", "empty": "empty",
                    "size": "size differs from iCloud"}[problem], path)
        if time.time() - last > 2:
            last = time.time()
            _save(account_id, state)
    LOGGER.info("File check: %d file(s), %d missing, %d empty, %d with a different size, "
                "%d deleted here and no longer synced from iCloud",
                state["checked"], state["missing"], state["empty"], state["size"], state["gone"])
