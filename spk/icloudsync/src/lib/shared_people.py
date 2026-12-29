"""
Shared People — who added which photo to the Shared Library.

Apple notes for every photo of the Shared Library who added it ("contributors",
an ID per iCloud user without a name) and when ("addedDate"). An account can
only ask for its own ID. So every account leaves its ID in its folder, and the
others look up there which account, and with it which NAS user, an ID belongs
to. People without an account in this app stay unknown and are left out.

UGREEN Photos cannot filter by that, but it can show a folder as an album. So
the photos of every other person are linked (hard links, no extra space) to

    Albums/From anna/2026/07/IMG_1.HEIC            added earlier
    Albums/From anna/New from anna/2026/12/…       added in the last 30 days

A photo is in one of the two folders only: UGREEN Photos shows it once per
folder it is in. The album of the upper folder includes the lower one.

In Immich the photos can get a tag instead, like "Shared/From anna".

Only links this module made are moved or removed, and only while the photo
itself is still in the folder of the Shared Library.
"""
import json
import logging
import os
import stat
import time

import config_manager
import fs_mode
import path_guard
import sync_manifest

LOGGER = logging.getLogger("shared_people")

STATE_FILE = "shared_people.json"
VERSION = 1
NEW_DAYS = 30
SAVE_EVERY = 60  # seconds; an interrupted first reading goes on from there
RETRIES = 3
TAG_AT_ONCE = 500
SHARED_DIR = "Shared"
ALBUMS_DIR = "Albums"


class Stopped(Exception):
    """The sync was stopped meanwhile."""


def _path(account_id):
    return os.path.join(config_manager.get_account_dir(account_id), STATE_FILE)


def _load(account_id):
    """me: ID of this account. zone, token, complete: how far the Shared
    Library was read. people: IDs, photos: asset -> [master, added (ms),
    positions in people]. root, links: link -> [photo, inode], both below root.
    tagged: tag in Immich -> records that got it."""
    state = {"version": VERSION, "me": "", "zone": "", "token": None, "complete": False,
             "people": [], "photos": {}, "root": "", "links": {}, "tagged": {}}
    try:
        with open(_path(account_id), encoding="utf-8") as f:
            saved = json.load(f)
        if saved["version"] == VERSION:
            state.update({k: v for k, v in saved.items() if k in state})
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return state


def _save(account_id, state):
    config_manager.atomic_write_json(_path(account_id), state)


def _forget_photos(state, zone):
    state.update(zone=zone, token=None, complete=False, people=[], photos={})


def _read_changes(account_id, photos_svc, state, stopped):
    """Bring state["photos"] up to date."""
    people = {p: i for i, p in enumerate(state["people"])}
    pages, saved, more = 0, time.monotonic(), True
    if not state["complete"]:
        LOGGER.info("Reading who added which photo to the Shared Library, this takes some minutes the first time")
    while more:
        for attempt in range(RETRIES + 1):
            if stopped():
                raise Stopped()
            try:
                records, token, more = photos_svc.shared_library_changes(state["token"])
                break
            except photos_svc.TokenExpired:
                raise
            except Exception as e:
                if attempt == RETRIES:
                    raise
                LOGGER.info("Reading the Shared Library failed, trying again: %s", e)
                time.sleep(3 * (attempt + 1))
        if more and token == state["token"]:
            raise RuntimeError("Apple does not go on in the list of changes")
        for asset, master, added, contributors in records:
            if master:
                state["photos"][asset] = [master, added, [people.setdefault(c, len(people)) for c in contributors]]
            else:
                state["photos"].pop(asset, None)
        state["people"], state["token"] = list(people), token
        pages += 1
        if more and time.monotonic() - saved > SAVE_EVERY:
            _save(account_id, state)
            saved = time.monotonic()
    state["complete"] = True
    LOGGER.info("Shared Library: %d page(s) of changes read, %d photo(s) of %d people",
                pages, len(state["photos"]), len(people))


def _refresh(account_id, photos_svc, state, stopped):
    zone = photos_svc.shared_library_zone_name
    if state["zone"] != zone:
        _forget_photos(state, zone)
    try:
        _read_changes(account_id, photos_svc, state, stopped)
    except photos_svc.TokenExpired:
        if not state["token"]:
            raise
        LOGGER.info("Apple does not accept the sync token any more, reading the Shared Library again")
        _forget_photos(state, zone)
        _read_changes(account_id, photos_svc, state, stopped)


def _names(own_id):
    """{ID: name} of the other accounts in this app."""
    names = {}
    for account in config_manager.get_accounts():
        person = _load(account["id"])["me"]
        if person and person != own_id:
            names[person] = account.get("owner") or account.get("apple_id", "").split("@")[0]
    return {p: n for p, n in names.items() if n}


def _component(label, name):
    """A name for a folder and album; the label comes from the web interface."""
    text = (label if "{0}" in label else label + " {0}").replace("{0}", name)
    text = "".join(c for c in text.replace("/", "_").replace("\\", "_") if c.isprintable())
    return text.strip(". ")[:100] or name


def _wanted(state, names, labels, rows, root, now):
    """({link: photo}, {folder: album name}), all below root."""
    files = {}
    prefix = os.path.join(root, SHARED_DIR) + os.sep
    for row in rows:
        if row["local_path"].startswith(prefix) and not row["record_id"].endswith(sync_manifest.SETTINGS_SUFFIX):
            files.setdefault(sync_manifest.photo_id(row["record_id"]), set()).add(row["local_path"][len(prefix):])
    folders = {}  # position in people -> (folder, folder of the new ones)
    for i, person in enumerate(state["people"]):
        if person in names:
            top = os.path.join(ALBUMS_DIR, _component(labels[0], names[person]))
            folders[i] = top, os.path.join(top, _component(labels[1], names[person]))
    links, new_since = {}, (now - NEW_DAYS * 86400) * 1000
    # Oldest first: of two entries for one file the newer one counts
    for master, added, people in sorted(state["photos"].values(), key=lambda p: p[1]):
        for i in people:
            if i in folders:
                for path in files.get(master, ()):
                    links.pop(os.path.join(folders[i][0], path), None)
                    links[os.path.join(folders[i][added >= new_since], path)] = os.path.join(SHARED_DIR, path)
    albums = {f: os.path.basename(f) for pair in folders.values() for f in pair
              if any(k.startswith(pair[0] + os.sep) for k in links)}
    return links, albums


def _inode(path):
    """Inode of a regular file, None for anything else."""
    try:
        st = os.lstat(path)
    except OSError:
        return None
    return st.st_ino if stat.S_ISREG(st.st_mode) else None


def _make_folder(root, path):
    path_guard.check_parent(root, os.path.join(path, "x"))
    missing = []
    while not os.path.isdir(path):
        missing.append(path)
        path = os.path.dirname(path)
    for folder in reversed(missing):
        os.mkdir(folder)
        fs_mode.ensure_readable(folder, folder=True)


def _drop_empty_folders(root, folder, keep):
    """Remove `folder` and those above it if empty, never `keep` or Albums."""
    while folder and folder not in keep and os.path.dirname(folder) not in ("", os.sep):
        try:
            os.rmdir(os.path.join(root, folder))
        except OSError:
            return
        folder = os.path.dirname(folder)


def _arrange(root, links, wanted, keep=()):
    """Make the links on disk match `wanted`. links: those made so far, is
    brought up to date. Returns the number of failures."""
    failed, emptied = 0, set()
    where = {}
    for link, (photo, _) in links.items():
        where.setdefault(photo, []).append(link)
    # The same photo in another place (added by two people) keeps both links
    for photo, places in where.items():
        where[photo] = [p for p in places if p not in wanted]
    for link, photo in wanted.items():
        source, dest = os.path.join(root, photo), os.path.join(root, link)
        inode = _inode(source)
        if inode is None:
            continue
        try:
            path_guard.check(root, source)
            if link in links:
                known = links[link][1]
                if known == inode:
                    continue  # also if the user removed the link: it stays away
                if _inode(dest) == known:  # Apple had a new version of the photo
                    path_guard.check_parent(root, dest)
                    os.remove(dest)
                    os.link(source, dest)
                    links[link] = [photo, inode]
                continue
            # From "New from" to the other folder: a move, so UGREEN Photos keeps
            # the photo and what it knows about it
            for old in where.get(photo, ()):
                if os.path.basename(old) == os.path.basename(link) and links.get(old, (0, 0))[1] == inode:
                    path = os.path.join(root, old)
                    if _inode(path) == inode and not os.path.lexists(dest):
                        _make_folder(root, os.path.dirname(dest))
                        path_guard.check_parent(root, path)
                        os.rename(path, dest)
                        emptied.add(os.path.dirname(old))
                    elif os.path.lexists(path):
                        continue
                    links[link] = links.pop(old)
                    break
            else:
                if not os.path.lexists(dest):
                    _make_folder(root, os.path.dirname(dest))
                    os.link(source, dest)
                elif _inode(dest) != inode:
                    continue  # somebody else's file
                links[link] = [photo, inode]
        except OSError as e:
            if not failed:
                LOGGER.warning("%s could not be linked: %s", link, e)
            failed += 1
    for link in [k for k in links if k not in wanted]:
        photo, inode = links[link]
        path = os.path.join(root, link)
        if os.path.lexists(path):
            # Without the photo in its own folder this may be the last copy
            if _inode(path) != inode or _inode(os.path.join(root, photo)) is None:
                continue
            try:
                path_guard.check_parent(root, path)
                os.remove(path)
            except OSError as e:
                LOGGER.warning("%s could not be removed: %s", link, e)
                failed += 1
                continue
        emptied.add(os.path.dirname(link))
        del links[link]
    for folder in sorted(emptied, key=len, reverse=True):
        _drop_empty_folders(root, folder, keep)
    return failed


def _tag(account_id, state, names, client, label):
    """Tag the photos of the others in Immich, each once: a tag the user
    removes stays away."""
    for i, person in enumerate(state["people"]):
        if person not in names:
            continue
        value = "/".join(_component(part, names[person]) if "{0}" in part else part
                         for part in label.split("/"))
        done = set(state["tagged"].get(value, []))
        records = {m + x for m, _, people in state["photos"].values() if i in people
                   for x in ("", "#edited", "#pair")} - done
        found = sorted((r, a) for r, a in sync_manifest.immich_asset_ids(account_id, sorted(records)).items() if a)
        if not found:
            continue
        tag_id = client.tag(value)
        for k in range(0, len(found), TAG_AT_ONCE):
            chunk = found[k:k + TAG_AT_ONCE]
            client.tag_assets(tag_id, sorted({a for _, a in chunk}))
            done.update(r for r, _ in chunk)
            state["tagged"][value] = sorted(done)
        LOGGER.info("Immich: %d photo(s) tagged %r", len(found), value)


def remove_links(account_id):
    """Before the photos move to another target folder, or when it is turned
    off. The next sync makes the links again where they belong."""
    state = _load(account_id)
    if state["links"]:
        _arrange(state["root"], state["links"], {})
        _save(account_id, state)


def after_sync(account_id, photos_svc, target_dir, labels, taken=(), stopped=lambda: False,
               immich=None):
    """labels: names of the two folders with {0} for the person, None if turned
    off. taken: folders of the synced albums, below the target folder.
    immich: (client, name of the tag with {0}) or None.
    Returns {folder: album name} for UGREEN Photos."""
    if not photos_svc.has_shared_library:
        labels = immich = None
    state = _load(account_id)
    if photos_svc.has_shared_library and not state["me"]:
        try:  # also if turned off: the others need it
            state["me"] = photos_svc.own_user_id()
            _save(account_id, state)
        except Exception as e:
            if labels or immich:
                raise
            LOGGER.info("The ID of the account could not be read: %s", e)
    if not labels:
        remove_links(account_id)
        state = _load(account_id)
        if not immich:
            return {}
    root = os.path.realpath(target_dir)
    try:
        _refresh(account_id, photos_svc, state, stopped)
    except Stopped:
        return {}
    finally:
        _save(account_id, state)  # also what was read before an error
    names = _names(state["me"])
    unknown = {p for p in state["people"] if p != state["me"] and p not in names}
    if unknown:
        LOGGER.info("%d people of the Shared Library belong to no account here (yet)", len(unknown))
    if immich:
        try:
            _tag(account_id, state, names, *immich)
        except Exception as e:
            LOGGER.warning("Immich: the photos could not be tagged by person: %s", e)
        _save(account_id, state)
    if not labels:
        return {}
    wanted, albums = _wanted(state, names, labels, sync_manifest.all_rows(account_id), root, time.time())
    for folder in [f for f in albums if f in taken]:
        LOGGER.warning("%r is the folder of an iCloud album, no photos of the Shared Library there", folder)
        wanted = {k: v for k, v in wanted.items() if not k.startswith(folder + os.sep)}
        albums = {f: n for f, n in albums.items() if f != folder and not f.startswith(folder + os.sep)}
    if state["root"] != root:
        state.update(root=root, links={})
    try:
        failed = _arrange(root, state["links"], wanted, keep=set(albums))
        for folder in albums:
            _make_folder(root, os.path.join(root, folder))
    finally:
        _save(account_id, state)
    LOGGER.info("Shared Library by person: %d file(s) in %d folder(s)%s", len(state["links"]), len(albums),
                ", %d failed" % failed if failed else "")
    return {os.path.join(root, f): n for f, n in albums.items()}
