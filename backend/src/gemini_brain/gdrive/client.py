"""
client.py — The Google Drive calls the agent needs: search files (also inside one folder) and read one file. All of them
only read: there is no upload, move, share or delete call here.

A file is turned into a small dict: its name, kind, size, modified date, folder name, the address to open it, and a `ref`
(file id + name) that the idmap swaps for a short id before the model sees it. Google Docs, Sheets and Slides are
exported to PDF or Excel when read; other Google types (Forms, Sites, Maps) cannot be read.
"""
from __future__ import annotations

import datetime as dt
import re
from typing import Any, Dict, List, Optional, Tuple

import requests

from gemini_brain.config.settings import settings
from gemini_brain.files import kind_of
from gemini_brain.files.reading import NotReadable
from gemini_brain.gdrive import oauth

API = "https://www.googleapis.com/drive/v3"
HTTP_TIMEOUT = 30
MAX_PARENT_LOOKUPS = 10
FOLDER = "application/vnd.google-apps.folder"
SHORTCUT = "application/vnd.google-apps.shortcut"
_FIELDS = "id,name,mimeType,size,modifiedTime,parents,webViewLink"

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
PPTX = "application/vnd.openxmlformats-officedocument.presentationml.presentation"

#: file_type -> the Drive mimeType condition.
TYPE_QUERY = {
    "pdf": "mimeType = 'application/pdf'",
    "word": f"(mimeType = '{DOCX}' or mimeType = 'application/msword' or mimeType = 'application/vnd.google-apps.document')",
    "excel": (f"(mimeType = '{XLSX}' or mimeType = 'application/vnd.ms-excel' or mimeType = 'text/csv' "
              "or mimeType = 'application/vnd.google-apps.spreadsheet')"),
    "powerpoint": (f"(mimeType = '{PPTX}' or mimeType = 'application/vnd.ms-powerpoint' "
                   "or mimeType = 'application/vnd.google-apps.presentation')"),
    "image": "mimeType contains 'image/'",
    "text": "mimeType = 'text/plain'",
    "folder": f"mimeType = '{FOLDER}'",
}
#: Google's own types -> (export mime type, extension added to the name).
EXPORTS = {
    "application/vnd.google-apps.document": ("application/pdf", ".pdf"),
    "application/vnd.google-apps.spreadsheet": (XLSX, ".xlsx"),
    "application/vnd.google-apps.presentation": ("application/pdf", ".pdf"),
}


class ApiError(Exception):
    def __init__(self, message: str, status: int = 0, reason: str = ""):
        super().__init__(message)
        self.message = message
        self.status = status
        self.reason = reason


def _call(user_id: int, path: str, params: Optional[Dict[str, Any]] = None, raw: bool = False):
    token = oauth.access_token(user_id)
    res = requests.get(API + path, params={"supportsAllDrives": "true", **(params or {})},
                       headers={"Authorization": f"Bearer {token}"}, timeout=HTTP_TIMEOUT)
    if res.status_code == 200:
        if raw:
            return res.content
        try:
            return res.json()
        except ValueError:
            return {}
    reason = ""
    try:
        reason = ((res.json().get("error") or {}).get("errors") or [{}])[0].get("reason") or ""
    except ValueError:
        pass
    if res.status_code == 404:
        raise ApiError("That file or folder was not found, or you cannot open it.", 404, reason)
    if res.status_code == 401 or (res.status_code == 403 and reason not in (
            "exportSizeLimitExceeded", "rateLimitExceeded", "userRateLimitExceeded", "downloadRestricted")):
        raise oauth.AuthError("Google Drive refused access. Connect Google Drive again.")
    raise ApiError(f"Google Drive answered {res.status_code}{' ' + reason if reason else ''}.", res.status_code, reason)


# ── turning Drive files into the shared shape ────────────────────────────────────────────────

def item(raw: Dict[str, Any], folder_names: Optional[Dict[str, str]] = None) -> Optional[Dict[str, Any]]:
    ident = raw.get("id")
    if not ident:
        return None
    name = raw.get("name") or "file"
    mime = raw.get("mimeType") or ""
    is_folder = mime == FOLDER
    native = mime.startswith("application/vnd.google-apps.") and not is_folder
    parent = (raw.get("parents") or [None])[0]
    return {
        "name": name,
        "kind": kind_of(name, mime, is_folder) if not native else
                {"document": "word", "spreadsheet": "excel", "presentation": "powerpoint"}.get(mime.rsplit(".", 1)[-1], "other"),
        "size_bytes": int(raw.get("size") or 0),
        "modified": raw.get("modifiedTime"),
        "folder": (folder_names or {}).get(parent, "") if parent else "",
        "open_url": raw.get("webViewLink"),
        "ref": {"id": ident, "name": name, **({"f": True} if is_folder else {})},
    }


# ── search ───────────────────────────────────────────────────────────────────────────────────

def _lit(text: str) -> str:
    """A string literal inside a Drive query: backslashes and single quotes escaped."""
    return "'" + str(text).replace("\\", "\\\\").replace("'", "\\'") + "'"


def _words(text: str) -> List[str]:
    return [w for w in re.split(r"\s+", re.sub(r"\s+", " ", str(text or "")).strip()) if w]


def build_query(criteria: Dict[str, Any], today: Any = None) -> Tuple[str, str]:
    """The Drive `q` string and a short description for the answer."""
    today = today or dt.date.today()
    parts = ["trashed = false"]
    said: List[str] = []
    words = _words(criteria.get("text"))[:10]
    for w in words:
        parts.append(f"(name contains {_lit(w)} or fullText contains {_lit(w)})")
    if words:
        said.append(f'words "{" ".join(words)}"')
    ftype = str(criteria.get("file_type") or "").strip().lower()
    if ftype in TYPE_QUERY:
        parts.append(TYPE_QUERY[ftype])
        said.append(ftype)
    folder = str(criteria.get("folder_id") or "").strip()
    if folder:
        parts.append(f"{_lit(folder)} in parents")
        said.append(f"in folder {criteria.get('folder_name') or ''}".strip())
    after = None
    days = criteria.get("newer_than_days")
    if days not in (None, ""):
        try:
            after = (today - dt.timedelta(days=max(1, min(3650, int(days))))).isoformat()
        except (TypeError, ValueError):
            after = None
    if not after:
        try:
            after = dt.date.fromisoformat(str(criteria.get("after") or "").strip()[:10]).isoformat()
        except ValueError:
            after = None
    if after:
        parts.append(f"modifiedTime > '{after}T00:00:00'")
        said.append(f"changed since {after}")
    return " and ".join(parts), ", ".join(said) or "newest"


def search(user_id: int, criteria: Dict[str, Any], max_results: int) -> Dict[str, Any]:
    q, description = build_query(criteria)
    data = _call(user_id, "/files", {
        "q": q, "pageSize": str(max_results), "orderBy": "modifiedTime desc", "fields": f"files({_FIELDS})",
        "corpora": "allDrives", "includeItemsFromAllDrives": "true",
    })
    raws = data.get("files") or []
    names: Dict[str, str] = {}
    for p in list(dict.fromkeys((r.get("parents") or [None])[0] for r in raws if r.get("parents")))[:MAX_PARENT_LOOKUPS]:
        try:
            names[p] = _call(user_id, f"/files/{p}", {"fields": "name"}).get("name") or ""
        except ApiError:
            names[p] = ""
    files = [f for f in (item(r, names) for r in raws) if f]
    return {"files": files, "description": description}


# ── one file ─────────────────────────────────────────────────────────────────────────────────

def download(user_id: int, ref: Dict[str, Any]) -> Tuple[bytes, str]:
    """The file's bytes and name; Google Docs, Sheets and Slides are exported. Raises NotReadable when it cannot be."""
    meta = _call(user_id, f"/files/{ref['id']}", {"fields": "id,name,mimeType,size,shortcutDetails"})
    if meta.get("mimeType") == SHORTCUT:
        target = (meta.get("shortcutDetails") or {}).get("targetId")
        if not target:
            raise NotReadable("This is a shortcut to a file that cannot be opened.")
        meta = _call(user_id, f"/files/{target}", {"fields": "id,name,mimeType,size"})
    mime = meta.get("mimeType") or ""
    name = meta.get("name") or ref.get("name") or "file"
    ident = meta["id"]
    if mime == FOLDER:
        raise NotReadable("This is a folder, not a file. Search inside it with its folder_id.")
    if mime in EXPORTS:
        export_mime, ext = EXPORTS[mime]
        try:
            content = _call(user_id, f"/files/{ident}/export", {"mimeType": export_mime}, raw=True)
        except ApiError as e:
            if e.reason == "exportSizeLimitExceeded":
                raise NotReadable("This Google file is too large for Google to export (10 MB limit).") from None
            raise
        return content, name if name.lower().endswith(ext) else name + ext
    if mime.startswith("application/vnd.google-apps."):
        raise NotReadable("This kind of Google file (a form, site or map) cannot be read.")
    size = int(meta.get("size") or 0)
    limit = settings.upload_max_bytes
    if size > limit:
        raise NotReadable(f"This file is {size / 1_048_576:.1f} MB. The limit is {limit // 1_048_576} MB.")
    try:
        return _call(user_id, f"/files/{ident}", {"alt": "media"}, raw=True), name
    except ApiError as e:
        if e.reason == "downloadRestricted":
            raise NotReadable("The owner has turned off downloads for this file.") from None
        raise
