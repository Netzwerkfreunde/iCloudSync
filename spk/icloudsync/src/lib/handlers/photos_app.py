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
        labels = [params.getvalue(k, "").strip()[:60] for k in ("label_from", "label_new")]
        data = photos_app.set_enabled(account_id, params.getvalue("enabled", "") == "true",
                                      params.getvalue("people", "") == "true", labels if all(labels) else None)
    else:
        return {"success": False, "error": {"code": 101, "message": "Unknown action"}}
    return {"success": True, "data": {
        "enabled": data["enabled"], "people": data["people"], "albums": len(data["done"]), "state": data["state"],
        "available": photos_app.available()}}
