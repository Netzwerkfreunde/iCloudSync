"""
NAS platform — what differs when the package does not run on Synology DSM.

On DSM this module is inert (CONTAINER is False) and the package behaves
exactly as upstream. In the UGREEN container (ugreen/, ICS_PLATFORM=container)
there are no DSM users, no shared-folder permissions and no File Station:

- Login is handled by ugreen/server.py, which passes the user on to api.cgi.
- The only places files may be written to are the NAS folders mounted into
  the container below /volume*. Everything else is the container's own,
  throw-away file system.

The mount check matters for two-way iCloud Drive sync: a folder that is not
mounted looks like an empty folder, which must never be taken for "the user
deleted everything".
"""
import os
import re

CONTAINER = os.environ.get("ICS_PLATFORM") == "container"

# The container has exactly one user, who is its administrator
ADMIN_USER = "admin"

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


def can_write(path):
    """May files be created at `path`? A folder that does not exist yet is
    judged by its nearest existing parent."""
    if not root_of(path):
        return False
    real = os.path.realpath(path)
    while not os.path.exists(real):
        real = os.path.dirname(real)
    return os.path.isdir(real) and os.access(real, os.W_OK | os.X_OK)


def default_target_dir():
    """Suggested photo folder: "Photos" in the first mounted NAS folder."""
    mounted = roots()
    return os.path.join(mounted[0], "Photos") if mounted else ""


def language():
    """Language of notifications (ICS_LANG: enu, ger, nld or chs)."""
    return os.environ.get("ICS_LANG", "")
