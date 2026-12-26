"""
UGREEN Photos Handler — albums in UGREEN Photos for one iCloud account.

Actions:
  get — whether it is on, whether it can work, outcome of the last sync
  set — turn it on or off
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.realpath(__file__))))

import config_manager
import photos_app


def handle(params):
    action = params.getvalue("action", "")
    account_id = params.getvalue("account_id", "").strip()
    if not account_id or not config_manager.get_account(account_id):
        return {"success": False, "error": {"code": 301, "message": "Unknown account"}}
    if action == "get":
        data = photos_app.load(account_id)
    elif action == "set":
        data = photos_app.set_enabled(account_id, params.getvalue("enabled", "") == "true")
    else:
        return {"success": False, "error": {"code": 101, "message": "Unknown action"}}
    return {"success": True, "data": {
        "enabled": data["enabled"], "albums": len(data["done"]), "state": data["state"],
        "available": photos_app.available()}}
