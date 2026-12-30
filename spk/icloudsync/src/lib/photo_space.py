"""
Photo Space — free space check of the photo sync.

Apple gives the size of a photo only together with its list entry, and
reading the whole list takes long. So the space needed is an estimate made
before the first download: number of missing photos x average size. If an
option for more files per photo was switched on later (EXTRAS), those of the
photos already saved are estimated from a sample of the list. It only warns. The sync goes on, and a volume that is really full still ends it
(see _DiskFullError in sync_engine).
"""
import json
import logging
import os
import sqlite3

import config_manager
import notifier
import sync_manifest

LOGGER = logging.getLogger("photo_space")

WARNING = "About %s to download, but only %s free on the volume of the target folder"
_PREFIX = "About "

SPACE_RESERVE = 1024 ** 3  # stays free, as for iCloud Drive

# With fewer synced photos than this, the average comes from Apple's list
MIN_KNOWN = 500
SAMPLE = 100  # photos per place in the list, taken at three places
EXTRA_PLACES = 10  # more of them for EXTRAS: RAW files often come in groups
STATE_FILE = ".photo_space"
# Options that save more files per photo. The camera settings (.AAE) are left
# out, they only have a few KB.
EXTRAS = ("live_photos", "raw_pairs", "edited_photos")
_EXTRAS_KEY = "@extras"  # in STATE_FILE, next to the keys of _key()
# A list this much shorter than Apple's count was not read completely. The
# count of the Shared Library includes some hidden and deleted photos.
LIST_TOLERANCE = 0.05

# A library and the albums whose photos it already contains
_LIBRARY_OF = {"albums": "photostream", "shared_library_albums": "shared_library"}


def size_text(n):
    for unit in ("B", "KB", "MB"):
        if n < 1024:
            return "%.0f %s" % (n, unit)
        n /= 1024.0
    return "%.1f GB" % n if n < 1024 else "%.1f TB" % (n / 1024.0)


def _weight(filename, size, sync_config):
    """Bytes a photo takes on the NAS; "both" keeps a JPG next to a HEIC."""
    size = size or 0
    if sync_config.get("formats") == "both" and (filename or "").lower().endswith((".heic", ".heif")):
        return 2 * size
    return size


def _known(account_id, target_dir, shared_dir):
    """Manifest rows by (is the Shared Library's "All Photos", album key)."""
    shared_root = os.path.join(target_dir, shared_dir) + os.sep
    out = {}
    for row in sync_manifest.all_rows(account_id):
        # Both libraries use the album key "All Photos"
        shared = row["album"] == "All Photos" and (row["local_path"] or "").startswith(shared_root)
        out.setdefault((shared, row["album"]), []).append(row)
    return out


def _entry_rows(known, album_name, folder_key):
    return known.get((folder_key == "shared_library", album_name), [])


def _photos(rows):
    return sum(1 for r in rows if r["record_id"] == sync_manifest.photo_id(r["record_id"]))


def _extra_files(photo, options):
    """The files besides the original that these options (EXTRAS) save."""
    from pyicloud_ipd.services.photos import EditedAsset, LiveVideoAsset, PairAsset
    if "live_photos" in options and photo.is_live:
        yield LiveVideoAsset(photo._master, photo._asset)
    if "raw_pairs" in options and photo.is_pair:
        yield PairAsset(photo._master, photo._asset)
    if "edited_photos" in options and photo.is_edited:
        yield EditedAsset(photo._master, photo._asset)


def _switched_on(sync_config):
    return [option for option in EXTRAS if sync_config.get(option)]


def _missing_extras(album, count, rows, options, sync_config):
    """Average bytes per saved photo that these options will still add: the
    files of the photos already on the NAS that are not there yet."""
    saved = {r["record_id"] for r in rows}
    places = 1 if album.sequential else max(1, min(EXTRA_PLACES, (count or 0) // SAMPLE))
    last = max(0, (count or 0) - SAMPLE)
    total, seen = 0, set()
    for offset in sorted({last * i // max(1, places - 1) for i in range(places)}):
        for photo in album.photos(limit=SAMPLE, offset=offset, direction="ASCENDING") or []:
            if photo.id in seen or photo.id not in saved:
                continue
            seen.add(photo.id)
            total += sum(_weight(extra.filename, extra.size, sync_config)
                         for extra in _extra_files(photo, options) if extra.manifest_id not in saved)
    return total / len(seen) if seen else 0


def _sample_average(album, count, sync_config):
    """Average size of some photos: from the start, middle and end of the list."""
    total = 0
    seen = set()
    # Lists of the shared database can only be read from start to end
    offsets = {0} if album.sequential else {0, max(0, count // 2), max(0, count - SAMPLE)}
    for offset in sorted(offsets):
        for photo in album.photos(limit=SAMPLE, offset=offset, direction="ASCENDING") or []:
            if photo.id in seen:
                continue
            seen.add(photo.id)
            total += _weight(photo.filename, photo.size, sync_config)
            total += sum(extra.size or 0 for extra in _extra_files(photo, _switched_on(sync_config)))
    return total / len(seen) if seen else 0


def _album(photos_svc, album_name, folder_key):
    if folder_key == "photostream":
        return photos_svc.full_library
    if folder_key == "shared_library":
        return photos_svc.shared_library
    if folder_key == "shared_library_albums":
        return photos_svc.shared_library_albums.get(album_name)
    if folder_key == "shared_albums":
        return photos_svc.shared_albums.get(album_name)
    return photos_svc.albums.get(album_name)


def _state_path(account_id):
    return os.path.join(config_manager.get_account_dir(account_id), STATE_FILE)


def _load_left(account_id):
    try:
        with open(_state_path(account_id)) as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _key(album_name, folder_key):
    return "%s/%s" % (folder_key, album_name)


def _difference(known, album_name, folder_key, count):
    """Apple's count minus synced photos. Negative if photos deleted in
    iCloud are still on the NAS."""
    return (count or 0) - _photos(_entry_rows(known, album_name, folder_key))


def estimate(account_id, photos_svc, plan, sync_config, target_dir, shared_dir, keep_local=True,
             always_kept=()):
    """Estimated bytes this run will add to the target volume.

    always_kept: folder keys whose files stay here even without keep_local."""
    known = _known(account_id, target_dir, shared_dir)
    left = _load_left(account_id)
    libraries = {p[1] for p in plan}
    hardlinks = sync_config.get("albums", {}).get("deduplicate_hardlinks", True)
    needs, kept = [], 0
    for album_name, folder_key, _sub, count, _latest in plan:
        own = None  # photos that are not in a library of this run
        if hardlinks and _LIBRARY_OF.get(folder_key) in libraries:
            # linked to the library's file, takes no space
            if folder_key != "albums" or "shared_library" in libraries:
                continue
            own = len(getattr(_album(photos_svc, album_name, folder_key), "shared_assets", ()))
            if not own:
                continue
        # The difference the last complete run left will not change now: names
        # already taken, entries Apple counts but does not list, photos
        # deleted in iCloud
        todo = (_difference(known, album_name, folder_key, count)
                - (left.get(_key(album_name, folder_key)) or 0))
        todo = max(0, min(todo, (count or 0) if own is None else own))
        rows = _entry_rows(known, album_name, folder_key)
        photos = _photos(rows)
        # Switched on since the last complete run: asked once, not every time
        complete = (left.get(_EXTRAS_KEY) or {}).get(_key(album_name, folder_key), ())
        new = [option for option in _switched_on(sync_config) if option not in complete]
        extras = 0
        if new and photos and own is None and folder_key != "shared_albums":  # those have no pairs or edits
            per_photo = _missing_extras(_album(photos_svc, album_name, folder_key), count, rows, new, sync_config)
            # The average below only knows the files saved so far
            extras = int(per_photo * (photos + (todo if photos >= MIN_KNOWN else 0)))
            if extras:
                LOGGER.info("%s: about %s for more files of the photos already saved (%s)",
                            album_name, size_text(extras), ", ".join(new))
        if not todo:
            average = 0
        elif photos >= MIN_KNOWN:
            average = sum(_weight(r["filename"], r["size"], sync_config) for r in rows) / photos
        else:
            average = _sample_average(_album(photos_svc, album_name, folder_key), count, sync_config)
        if folder_key in always_kept:
            kept += int(todo * average) + extras
        else:
            needs.append(int(todo * average) + extras)
    if not needs:
        return kept
    # Uploaded to Immich and deleted here after each album: never all at once
    return kept + (sum(needs) if keep_local else max(needs))


def check(account_id, photos_svc, plan, sync_config, target_dir, shared_dir, progress, keep_local=True,
          always_kept=()):
    """Warn when the photos to download will probably not fit. Never raises:
    a failed estimate must not stop a sync."""
    try:
        need = estimate(account_id, photos_svc, plan, sync_config, target_dir, shared_dir, keep_local, always_kept)
        st = os.statvfs(target_dir)
        free = st.f_bavail * st.f_frsize
        LOGGER.info("About %s to download, %s free", size_text(need), size_text(free))
        if need == 0 or need <= free - SPACE_RESERVE:
            notifier.clear_marker(account_id, "photo_space")
            return True
        LOGGER.warning(WARNING, size_text(need), size_text(free))
        progress.warnings = (progress.warnings or []) + [WARNING % (size_text(need), size_text(free))]
        progress.save()
        apple_id = (config_manager.get_account(account_id) or {}).get("apple_id", "")
        notifier.notify(account_id, "photo_space", "photo_space_title", "photo_space_msg",
                        args=[apple_id, size_text(need), size_text(free)],
                        throttle_hours=24, apple_id=apple_id)
        return False
    except Exception:
        LOGGER.warning("Free space check not possible", exc_info=True)
        return True


def finished(account_id, plan, target_dir, shared_dir, progress, delivered, sync_config):
    """After a complete run: everything did fit, so the warning is outdated.
    Remember the difference that is left and which files per photo were
    saved, for the next estimate.

    delivered: {(folder_key, album_name): photos Apple listed in this run}"""
    progress.warnings = [w for w in progress.warnings or []
                         if not (isinstance(w, str) and w.startswith(_PREFIX))]
    if progress.failed_photos:
        return  # those are tried again and do need space
    switched_on = _switched_on(sync_config)
    try:
        known, left = _known(account_id, target_dir, shared_dir), _load_left(account_id)
        for album_name, folder_key, _sub, count, _latest in plan:
            listed = delivered.get((folder_key, album_name))
            if listed is None or listed < (count or 0) * (1 - LIST_TOLERANCE):
                continue  # list not read to its end: the rest is still to come
            left[_key(album_name, folder_key)] = _difference(known, album_name, folder_key, count)
            left.setdefault(_EXTRAS_KEY, {})[_key(album_name, folder_key)] = switched_on
        config_manager.atomic_write_json(_state_path(account_id), left)
    except (OSError, sqlite3.Error):
        LOGGER.warning("Could not remember the missing photos", exc_info=True)
