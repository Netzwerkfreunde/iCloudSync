"""
Creates albums in UGREEN Photos. The only part of the app that stays root.

UGREEN Photos has a command line tool, but only root reaches its service, and
whoever does can act as any NAS user. So the web interface and the sync never
get there. They ask this process, over a socket only they can use, and it can
do one thing: create a conditional album ("all photos in this folder") for the
user the folder belongs to. It never changes or deletes anything.

Request and answer are one line of JSON each:

    {"user": "anna", "albums": [{"name": "Rome", "path": "/volume1/@home/anna/…/Rome"}]}
    {"created": [path…], "existing": […], "taken": […], "unknown": […]}

    taken: another album has this name; unknown: UGREEN Photos does not know
    the folder (yet). {"error": text} if UGREEN Photos did not answer.

The tool and its libraries are mounted from the NAS (docker-compose.yml);
nothing of UGREEN's is part of the image. UGREEN does not document it for
others (seen in UGREEN Photos 2.7), so an update can break this.
"""
import csv
import io
import json
import logging
import os
import pwd
import re
import socket
import socketserver
import struct
import subprocess
import sys
import uuid

LOGGER = logging.getLogger("photos-albums")

TOOL = os.environ.get("ICS_PHOTOS_TOOL") or "/ugos/photos/bin/ug-photo-cli"
LIBRARIES = "/ugos/lib"
SERVICE = os.environ.get("ICS_PHOTOS_SERVICE") or "/run/ugreen/grpc/ugreen.photo.internal.grpc.sock"
SOCKET = os.environ.get("ICS_ALBUMS_SOCKET") or "/run/icloudsync/albums.sock"
MAX_REQUEST = 4 * 1024 * 1024
PAGE = 1000

CONDITION = 2             # album_type
ONE_FOLDER = 3            # dir_range.storage_type
PERSONAL, SHARED = 2, 1   # dir_range.folder_type


class PhotosError(Exception):
    pass


def locate(path, user, homes, default_uid):
    """(uid, path as UGREEN Photos writes it, folder type) of a NAS folder, or
    None if `user` has no business there."""
    if not isinstance(path, str) or not re.match(r"/volume[^/]*/", path) or re.search(r"[\0\r\n]", path):
        return None
    # A link would lead Photos somewhere else than what was checked here
    if os.path.realpath(path) != path or not os.path.isdir(path):
        return None
    home = re.match(r"(/volume.*?/@home/([^/]+))/", path)
    if home:
        if homes and home.group(2) != user:
            return None
        uid = os.stat(home.group(1)).st_uid
        if not uid and not homes:
            uid = default_uid  # only a subfolder is mounted, Docker made the rest
        found = uid, "/home/%s/%s" % (home.group(2), path[home.end():]), PERSONAL
    else:
        uid = default_uid
        if homes:
            if not user or "/" in user or user.startswith("."):
                return None
            try:
                uid = os.stat(os.path.join(homes, user)).st_uid
            except OSError:
                return None
        found = uid, path, SHARED
    return found if uid else None  # never as root


class Photos:
    """UGREEN Photos as one NAS user."""

    def __init__(self, uid):
        self.uid = uid

    def _call(self, *args):
        try:
            done = subprocess.run(
                [TOOL, "--uid", str(self.uid), "--lang", "en-US", "--session-id", str(uuid.uuid4()), *args],
                env={"LD_LIBRARY_PATH": LIBRARIES, "PATH": os.environ.get("PATH", "")},
                stdin=subprocess.DEVNULL, capture_output=True, timeout=90)
            answer = json.loads(done.stdout or done.stderr)
        except subprocess.TimeoutExpired:
            raise PhotosError("UGREEN Photos did not answer in time") from None
        except OSError as e:
            raise PhotosError("UGREEN Photos could not be asked: %s" % e.strerror) from None
        except ValueError:
            LOGGER.error("%s: %s", args[0], (done.stderr or done.stdout)[-300:].decode("utf-8", "replace"))
            raise PhotosError("Unexpected answer of UGREEN Photos") from None
        if not isinstance(answer, dict) or answer.get("ok") is not True or not isinstance(answer.get("data"), dict):
            error = answer.get("error") if isinstance(answer, dict) else None
            raise PhotosError("UGREEN Photos refused: %s" % str((error or {}).get("message", "no reason given"))[:200])
        return answer["data"]

    def known(self, paths):
        """Those of the folders UGREEN Photos has read in."""
        found = set()
        for i in range(0, len(paths), 50):
            args = []
            for path in paths[i:i + 50]:
                quoted = io.StringIO()  # the tool splits at commas, like CSV
                csv.writer(quoted, quoting=csv.QUOTE_ALL, lineterminator="").writerow([path])
                args += ["--path", quoted.getvalue()]
            found.update(f.get("path") for f in self._call("+folder-info", *args).get("folders") or [])
        return found

    def albums(self):
        """({folder of a conditional album}, {names of all own albums})"""
        folders, names, page = set(), set(), 1
        while True:
            items = self._call("+albums", "--album-select", "my", "--sort-by", "create-time", "--asc",
                               "--page", str(page), "--page-size", str(PAGE)).get("items")
            for album in items or []:
                names.add(str(album.get("album_name", "")).strip().casefold())
                if album.get("album_type") == CONDITION:
                    ranges = self._call("+album", "--album-uuid", album["album_uuid"], "--get-type", "full").get("dir_range") or []
                    if len(ranges) == 1 and ranges[0].get("dir"):
                        folders.add(ranges[0]["dir"].rstrip("/"))
            if len(items or []) < PAGE:
                return folders, names
            page += 1

    def create(self, name, path, folder_type):
        data = self._call("+create-album", "--request-json", json.dumps({
            "albumName": name, "albumType": "ALBUM_TYPE_CONDITION",
            "dirRange": [{"dir": path, "storage_type": ONE_FOLDER, "status": 0, "folder_type": folder_type}]}))
        if not data.get("album_uuid"):
            raise PhotosError("UGREEN Photos did not confirm the album")


def register(uid):
    """The tool looks up the user's role in /etc/passwd. In the container
    everybody is an ordinary user; that is enough for the own folders."""
    try:
        pwd.getpwuid(uid)
    except KeyError:
        with open("/etc/passwd", "a") as f:
            f.write("nas%d:x:%d:100::/nonexistent:/bin/false\n" % (uid, uid))
    with open("/etc/group", "r+") as f:
        if not re.search(r"^admin:", f.read(), re.M):  # the tool asks for this group
            f.write("admin:x:59999:\n")


def create_albums(request, homes, default_uid):
    result = {"created": [], "existing": [], "taken": [], "unknown": []}
    by_uid = {}
    for album in request["albums"]:
        name, path = str(album["name"]).strip()[:200], album["path"]
        found = locate(path, request.get("user"), homes, default_uid)
        if not found or not name:
            LOGGER.warning("Not allowed or not there: %r", path)
            result["unknown"].append(path)
            continue
        by_uid.setdefault(found[0], []).append((name, path) + found[1:])
    try:
        for uid, albums in by_uid.items():
            register(uid)
            photos = Photos(uid)
            known = photos.known([a[2] for a in albums])
            folders, names = photos.albums()
            for name, path, photos_path, folder_type in albums:
                if photos_path in folders:
                    result["existing"].append(path)
                elif photos_path not in known:
                    result["unknown"].append(path)
                elif name.casefold() in names:
                    result["taken"].append(path)
                else:
                    photos.create(name, photos_path, folder_type)
                    names.add(name.casefold())
                    result["created"].append(path)
    except PhotosError as e:
        LOGGER.warning("%s", e)
        result["error"] = str(e)  # what was created before is still reported
    return result


class Handler(socketserver.StreamRequestHandler):
    timeout = 30

    def handle(self):
        _, uid, _ = struct.unpack("3i", self.connection.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
        if uid != self.server.client_uid:
            LOGGER.warning("Refused a request of uid %d", uid)
            return
        try:
            line = self.rfile.readline(MAX_REQUEST)
            answer = create_albums(json.loads(line), self.server.homes, self.server.client_uid)
        except (ValueError, KeyError, TypeError, OSError) as e:
            LOGGER.warning("Bad request: %r", e)
            answer = {"error": "Bad request"}
        self.wfile.write(json.dumps(answer).encode() + b"\n")


class Server(socketserver.UnixStreamServer):
    """One request at a time, so that no album is created twice."""

    def __init__(self, client_uid, client_gid, homes=""):
        self.client_uid, self.homes = client_uid, os.path.normpath(homes) if homes else ""
        os.makedirs(os.path.dirname(SOCKET), exist_ok=True)
        if os.path.lexists(SOCKET):
            os.unlink(SOCKET)
        old = os.umask(0o177)
        try:
            super().__init__(SOCKET, Handler)
        finally:
            os.umask(old)
        os.chown(SOCKET, client_uid, client_gid)


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    if not os.path.exists(TOOL) or not os.path.isdir(os.path.dirname(SERVICE)):
        LOGGER.error("UGREEN Photos is not mounted completely, see docker-compose.yml")
        return 1
    server = Server(int(os.environ["PUID"]), int(os.environ["PGID"]), os.environ.get("ICS_HOMES", ""))
    LOGGER.info("Ready to create albums in UGREEN Photos")
    server.serve_forever()


if __name__ == "__main__":
    sys.exit(main())
