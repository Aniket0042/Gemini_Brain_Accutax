"""
upload.py — The one write call to SharePoint and OneDrive: save a file the assistant made (a report) into a folder.

Needs Files.ReadWrite.All. The folder is one the person picked (a folder file_id from a listing) or, by default, a
folder named FOLDER_NAME at the top of their own OneDrive, made on the first save. A name that is already taken gets a
number added by Microsoft (conflictBehavior rename): nothing is ever overwritten. No move, share or delete call exists.
"""
from __future__ import annotations

from typing import Any, Dict
from urllib.parse import quote

import requests

from gemini_brain.sharepoint import client, oauth

FOLDER_NAME = "Accutax AI Reports"
HTTP_TIMEOUT = 120


def _send(user_id: int, method: str, path: str, **kw: Any) -> Dict[str, Any]:
    token = oauth.access_token(user_id)
    headers = {"Authorization": f"Bearer {token}", **(kw.pop("headers", None) or {})}
    res = requests.request(method, client.API + path, headers=headers, timeout=HTTP_TIMEOUT, **kw)
    if res.status_code in (200, 201):
        try:
            return res.json()
        except ValueError:
            return {}
    if res.status_code == 404:
        raise client.ApiError("That folder was not found, or you cannot open it.", 404)
    if res.status_code in (401, 403):
        raise oauth.AuthError("SharePoint did not allow saving. Connect SharePoint again and allow saving files, "
                              "or pick a folder you can add files to.")
    raise client.ApiError(f"SharePoint answered {res.status_code} while saving.", res.status_code)


def default_folder(user_id: int) -> Dict[str, Any]:
    """The report folder in the person's OneDrive as a ref ({d, i, name, web}), created when it is not there yet."""
    try:
        got = _send(user_id, "GET", f"/me/drive/root:/{quote(FOLDER_NAME)}")
    except client.ApiError as e:
        if e.status != 404:
            raise
        got = _send(user_id, "POST", "/me/drive/root/children",
                    json={"name": FOLDER_NAME, "folder": {}, "@microsoft.graph.conflictBehavior": "fail"})
    drive = (got.get("parentReference") or {}).get("driveId")
    return {"d": drive, "i": got["id"], "name": got.get("name") or FOLDER_NAME, "web": got.get("webUrl") or ""}


def upload(user_id: int, ref: Dict[str, Any], name: str, content: bytes, mime: str) -> Dict[str, Any]:
    """Create the file in the folder `ref` ({d, i}); returns {name, web_url}."""
    got = _send(user_id, "PUT", f"/drives/{ref['d']}/items/{ref['i']}:/{quote(name)}:/content",
                params={"@microsoft.graph.conflictBehavior": "rename"}, data=content,
                headers={"Content-Type": mime or "application/octet-stream"})
    return {"name": got.get("name") or name, "web_url": got.get("webUrl") or ""}
