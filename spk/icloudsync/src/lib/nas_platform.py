"""
NAS platform — what differs when the package does not run on Synology DSM.

On DSM this module is inert (CONTAINER is False) and the package behaves
exactly as upstream. In the UGREEN container (ugreen/, ICS_PLATFORM=container)
there are no DSM users, no shared-folder permissions and no File Station:

- Login is handled by ugreen/server.py, which passes the user on to api.cgi.
- The only places files may be written to are the NAS folders mounted into
  the container below /volume*. Everything else is the container's own,
  throw-away file system.

With ICS_HOMES (the mounted folder that holds the NAS users' home folders)
several NAS users can sign in. Each may use the own home folder; the other
mounted folders are for administrators. Nobody, administrators included, gets
into another user's home folder.

The mount check matters for two-way iCloud Drive sync: a folder that is not
mounted looks like an empty folder, which must never be taken for "the user
deleted everything".
"""
import json
import os
import re

CONTAINER = os.environ.get("ICS_PLATFORM") == "container"

# The administrator who signs in with the app password. With NAS users, set
# this to the administrator's NAS user name: both logins are then one user.
ADMIN_USER = os.environ.get("ICS_ADMIN_USER") or "admin"

# Folder with the NAS users' home folders, "" without NAS users
HOMES = os.path.normpath(os.environ["ICS_HOMES"]) if os.environ.get("ICS_HOMES") else ""

# {user: {"admin": bool}}, written by ugreen/server.py at every NAS login. A
# file, because the scheduler needs to know without anybody being signed in.
USERS_FILE = os.path.join(os.environ.get("SYNOPKG_PKGVAR", "/config"), "users.json")

_MOUNTINFO = os.environ.get("ICS_MOUNTINFO", "/proc/self/mountinfo")


def _unescape(path):
    """mountinfo writes blanks and backslashes as octal escapes (\\040)."""
    raw = re.sub(rb"\\([0-7]{3})", lambda m: bytes([int(m.group(1), 8)]), os.fsencode(path))
    return os.fsdecode(raw)


def roots():
    """NAS folders mounted into the container, e.g. ["/volume1/iCloud"].

    Read from the kernel on every call: a mount can disappear at runtime.
    Mounts inside another mounted folder are left out.
    """
    points = set()
    try:
        with open(_MOUNTINFO, "r", errors="surrogateescape") as f:
            for line in f:
                fields = line.split(" ")
                if len(fields) > 4 and fields[4].startswith("/volume"):
                    points.add(_unescape(fields[4]))
    except OSError:
        return []
    out = []
    for p in sorted(points):
        if os.path.isdir(p) and not any(p.startswith(o + "/") for o in out):
            out.append(p)
    return out


def root_of(path):
    """The mounted folder that contains `path` (symlinks resolved), or None."""
    if not path or not os.path.isabs(path):
        return None
    real = os.path.realpath(path)
    for r in roots():
        if real == r or real.startswith(r + "/"):
            return r
    return None


def is_admin(user):
    if not user:
        return False
    if user == ADMIN_USER:
        return True
    try:
        with open(USERS_FILE, "r", encoding="utf-8") as f:
            return json.load(f)[user]["admin"] is True
    except (OSError, ValueError, KeyError, TypeError):
        return False


def home_of(user):
    """The NAS user's home folder, "" if there is none."""
    if not HOMES or not user or "/" in user or "\0" in user or user[0] in ".@#":
        return ""
    home = os.path.join(HOMES, user)
    if os.path.islink(home) or not os.path.isdir(home) or not root_of(home):
        return ""
    return home


def allowed_roots(user):
    """The folders this user may choose a target in."""
    home = home_of(user)
    out = [home] if home else []
    if is_admin(user):
        for r in roots():
            # Neither the folder with everybody's homes nor one inside it
            if not HOMES or not _inside(HOMES, r) and not _inside(r, HOMES):
                out.append(r)
    return out


def _inside(path, folder):
    return path == folder or path.startswith(folder.rstrip("/") + "/")


def allowed(path, user):
    """May `user` use `path` (symlinks resolved)? Includes the mount check."""
    if not root_of(path):
        return False
    real = os.path.realpath(path)
    return any(_inside(real, os.path.realpath(r)) for r in allowed_roots(user))


def can_write(path, user):
    """May `user` have files created at `path`? A folder that does not exist
    yet is judged by its nearest existing parent."""
    if not allowed(path, user):
        return False
    real = os.path.realpath(path)
    while not os.path.exists(real):
        real = os.path.dirname(real)
    return os.path.isdir(real) and os.access(real, os.W_OK | os.X_OK)


def default_target_dir():
    """Suggested photo folder: "Photos" in the first mounted NAS folder that
    is not made of home folders (those are suggested per user, home_of)."""
    mounted = [r for r in roots() if not HOMES or not _inside(HOMES, r) and not _inside(r, HOMES)]
    return os.path.join(mounted[0], "Photos") if mounted else ""


def language():
    """Language of notifications (ICS_LANG: enu, ger, nld or chs)."""
    return os.environ.get("ICS_LANG", "")
