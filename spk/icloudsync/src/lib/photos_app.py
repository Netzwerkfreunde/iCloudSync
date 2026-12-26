"""
Albums in UGREEN Photos: after a sync, every album folder becomes a conditional
album there. The work is done by ugreen/photos_albums.py, which alone has the
rights for it; this module decides what is wanted and remembers the outcome.
"""
import json
import logging
import os
import socket
import time

import config_manager

LOGGER = logging.getLogger("photos_app")

SOCKET = os.environ.get("ICS_ALBUMS_SOCKET") or "/run/icloudsync/albums.sock"
FOLDERS = {"albums": "Albums", "shared_library_albums": "Albums", "shared_albums": "Shared Albums"}


def available():
    """False without the UGREEN Photos lines in docker-compose.yml."""
    return os.path.exists(SOCKET)


def _file(account_id):
    return os.path.join(config_manager.get_account_dir(account_id), "photos_app.json")


def load(account_id):
    """enabled; done: folders that got their album. They are not asked for
    again, so an album the user deletes in UGREEN Photos stays deleted."""
    data = {"enabled": False, "done": [], "state": {}}
    try:
        with open(_file(account_id), "r", encoding="utf-8") as f:
            saved = json.load(f)
        data.update({k: v for k, v in saved.items() if k in data})
    except (FileNotFoundError, ValueError):
        pass
    return data


def save(account_id, data):
    config_manager.atomic_write_json(_file(account_id), data)


def set_enabled(account_id, enabled):
    data = load(account_id)
    if enabled != data["enabled"]:
        data = {"enabled": enabled, "done": [], "state": {}}  # off and on again starts over
        save(account_id, data)
    return data


def _ask(request):
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
        s.settimeout(1800)
        s.connect(SOCKET)
        s.sendall(json.dumps(request).encode() + b"\n")
        with s.makefile("rb") as f:
            return json.loads(f.readline())


def after_sync(account_id, plan, target_dir):
    """plan: the engine's list of (album, folder key, subfolder, …). Without a
    subfolder it is "All Photos", which is no album."""
    data = load(account_id)
    if not data["enabled"]:
        return
    root, wanted = os.path.realpath(target_dir), {}
    for _, folder_key, subfolder, *_ in plan:
        path = os.path.join(root, FOLDERS[folder_key], subfolder) if subfolder and folder_key in FOLDERS else ""
        if path and path not in data["done"] and os.path.isdir(path):
            wanted[path] = os.path.basename(subfolder)
    state = {"at": int(time.time()), "created": 0, "waiting": [], "taken": [], "error": ""}
    if wanted:
        try:
            owner = (config_manager.get_account(account_id) or {}).get("owner", "")
            answer = _ask({"user": owner, "albums": [{"name": n, "path": p} for p, n in wanted.items()]})
            state["error"] = answer.get("error", "")
            state["created"] = len(answer.get("created", []))
            state["waiting"] = [wanted[p] for p in answer.get("unknown", [])]
            state["taken"] = [wanted[p] for p in answer.get("taken", [])]
            data["done"] += answer.get("created", []) + answer.get("existing", [])
        except (OSError, ValueError, KeyError, AttributeError) as e:
            state["error"] = "The connection to UGREEN Photos failed: %s" % e
        LOGGER.info("UGREEN Photos: %d album(s) created, %d folder(s) not known yet, %d name(s) taken%s",
                    state["created"], len(state["waiting"]), len(state["taken"]),
                    ", " + state["error"] if state["error"] else "")
    # Settings may have been changed meanwhile
    if load(account_id)["enabled"]:
        save(account_id, dict(data, state=state))
