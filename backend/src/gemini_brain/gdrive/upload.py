"""
upload.py — The one write call to Google Drive: save a file the assistant made (a report) into a folder it creates.

Needs the drive.file scope, which lets the app see and change only files it created itself. So the report goes into a
folder named FOLDER_NAME in My Drive, made on the first save and found again by name after that; it cannot be put into
an existing folder of the person's. Nothing is overwritten, moved, shared or deleted: every save creates a new file.
"""
from __future__ import annotations

import json
import secrets
from typing import Any, Dict

import requests

from gemini_brain.gdrive import client, oauth

UPLOAD = "https://www.googleapis.com/upload/drive/v3/files"
FOLDER_NAME = "Accutax AI Reports"
HTTP_TIMEOUT = 120


def _check(res: requests.Response) -> Dict[str, Any]:
    if res.status_code in (200, 201):
        try:
            return res.json()
        except ValueError:
            return {}
    if res.status_code in (401, 403):
        raise oauth.AuthError("Google Drive did not allow saving. Connect Google Drive again and allow saving files.")
    raise client.ApiError(f"Google Drive answered {res.status_code} while saving.", res.status_code)


def ensure_folder(user_id: int) -> Dict[str, Any]:
    """The report folder ({id, name, webViewLink}), created when it is not there yet."""
    token = oauth.access_token(user_id)
    headers = {"Authorization": f"Bearer {token}"}
    q = f"name = '{FOLDER_NAME}' and mimeType = '{client.FOLDER}' and trashed = false"
    found = client._call(user_id, "/files", {"q": q, "fields": "files(id,name,webViewLink)", "pageSize": "1"})
    if (found.get("files") or []):
        return found["files"][0]
    res = requests.post(f"{client.API}/files", params={"fields": "id,name,webViewLink"}, headers=headers,
                        json={"name": FOLDER_NAME, "mimeType": client.FOLDER}, timeout=client.HTTP_TIMEOUT)
    return _check(res)


def upload(user_id: int, name: str, content: bytes, mime: str, folder_id: str) -> Dict[str, Any]:
    """Create the file in the folder; returns {id, name, webViewLink}."""
    token = oauth.access_token(user_id)
    boundary = "accutax" + secrets.token_hex(8)
    meta = json.dumps({"name": name, "parents": [folder_id]})
    body = (f"--{boundary}\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n{meta}\r\n"
            f"--{boundary}\r\nContent-Type: {mime or 'application/octet-stream'}\r\n\r\n").encode() \
        + content + f"\r\n--{boundary}--".encode()
    res = requests.post(UPLOAD, params={"uploadType": "multipart", "fields": "id,name,webViewLink"},
                        headers={"Authorization": f"Bearer {token}", "Content-Type": f"multipart/related; boundary={boundary}"},
                        data=body, timeout=HTTP_TIMEOUT)
    return _check(res)
