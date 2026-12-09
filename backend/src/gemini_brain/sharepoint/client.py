"""
client.py — The Microsoft Graph calls the agent needs for SharePoint and OneDrive: search files, list a folder, read one
file. All of them only read: there is no upload, move, share or delete call here.

A file is turned into a small dict: its name, kind, size, modified date, folder (from its web address), the address to
open it, and a `ref` (drive id + item id + name) that tools/sharepoint's idmap swaps for a short id before the model
sees it.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import unquote, urlparse

import requests

from gemini_brain.config.settings import settings
from gemini_brain.files import kind_of
from gemini_brain.files.reading import NotReadable
from gemini_brain.sharepoint import oauth

API = "https://graph.microsoft.com/v1.0"
HTTP_TIMEOUT = 25
MAX_SITES = 10
MAX_LIBRARIES_PER_SITE = 5
FOLDER_PAGE = 100
_ITEM_FIELDS = "id,name,size,file,folder,webUrl,lastModifiedDateTime,parentReference"

#: file_type -> the file extensions Graph search is limited to.
EXTENSIONS = {
    "pdf": ("pdf",), "word": ("doc", "docx", "rtf", "odt"), "excel": ("xls", "xlsx", "xlsm", "csv"),
    "powerpoint": ("ppt", "pptx"), "image": ("png", "jpg", "jpeg", "tif", "tiff"), "text": ("txt", "md"),
}


class ApiError(Exception):
    def __init__(self, message: str, status: int = 0):
        super().__init__(message)
        self.message = message
        self.status = status


def _request(user_id: int, method: str, path: str, params: Optional[Dict[str, Any]] = None,
             body: Optional[Dict[str, Any]] = None, raw: bool = False):
    token = oauth.access_token(user_id)
    res = requests.request(method, API + path, params=params or None, json=body,
                           headers={"Authorization": f"Bearer {token}"}, timeout=HTTP_TIMEOUT)
    if res.status_code == 404:
        raise ApiError("That file, folder or site was not found, or you cannot open it.", 404)
    if res.status_code in (401, 403):
        raise oauth.AuthError("SharePoint refused access. Connect SharePoint again.")
    if res.status_code != 200:
        detail = ""
        try:
            detail = (res.json().get("error") or {}).get("code") or ""
        except ValueError:
            pass
        raise ApiError(f"SharePoint answered {res.status_code}{' ' + detail if detail else ''}.", res.status_code)
    if raw:
        return res.content
    try:
        return res.json()
    except ValueError:
        return {}


# ── turning Graph items into the shared shape ────────────────────────────────────────────────

def folder_from_url(web_url: str) -> str:
    """'https://x.sharepoint.com/sites/Finance/Shared Documents/Bills/a.pdf' -> 'Finance / Shared Documents / Bills'."""
    try:
        parts = [unquote(p) for p in urlparse(web_url or "").path.split("/") if p]
    except ValueError:
        return ""
    if parts and parts[0].lower() in ("sites", "teams", "personal"):
        parts = parts[1:]
    return " / ".join(parts[:-1])


def item(raw: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """One driveItem as the model's file entry, or None when it has no id or drive."""
    parent = raw.get("parentReference") or {}
    drive, ident = parent.get("driveId"), raw.get("id")
    if not drive or not ident:
        return None
    name = raw.get("name") or "file"
    is_folder = "folder" in raw
    mime = (raw.get("file") or {}).get("mimeType") or ""
    return {
        "name": name,
        "kind": kind_of(name, mime, is_folder),
        "size_bytes": int(raw.get("size") or 0),
        "modified": raw.get("lastModifiedDateTime"),
        "folder": folder_from_url(raw.get("webUrl") or ""),
        "open_url": raw.get("webUrl"),
        "ref": {"d": drive, "i": ident, "name": name, **({"f": True} if is_folder else {})},
    }


# ── search ───────────────────────────────────────────────────────────────────────────────────

def _words(text: str) -> List[str]:
    return [w for w in re.split(r"\s+", re.sub(r'["\\()]', " ", str(text or "")).strip()) if w]


def build_query(criteria: Dict[str, Any], today: Any = None) -> Tuple[str, str]:
    """The KQL query string and a short description for the answer."""
    import datetime as dt
    today = today or dt.date.today()
    words = _words(criteria.get("text"))[:10]
    ftype = str(criteria.get("file_type") or "").strip().lower()
    exts = EXTENSIONS.get(ftype)
    days = criteria.get("newer_than_days")
    after = None
    if days not in (None, ""):
        try:
            after = (today - dt.timedelta(days=max(1, min(3650, int(days))))).isoformat()
        except (TypeError, ValueError):
            after = None
    if not after:
        raw = str(criteria.get("after") or "").strip()[:10]
        try:
            after = dt.date.fromisoformat(raw).isoformat()
        except ValueError:
            after = None
    parts: List[str] = list(words)
    said: List[str] = [f'words "{" ".join(words)}"'] if words else []
    if exts:
        parts.append("(" + " OR ".join(f"filetype:{e}" for e in exts) + ")")
        said.append(ftype)
    if after:
        parts.append(f"LastModifiedTime>={after}")
        said.append(f"changed since {after}")
    return " ".join(parts) or "*", ", ".join(said) or "newest"


def _query(user_id: int, query: str, size: int) -> List[Dict[str, Any]]:
    body = {"requests": [{"entityTypes": ["driveItem"], "query": {"queryString": query}, "from": 0, "size": size}]}
    data = _request(user_id, "POST", "/search/query", body=body)
    out: List[Dict[str, Any]] = []
    for value in data.get("value") or []:
        for container in value.get("hitsContainers") or []:
            for hit in container.get("hits") or []:
                shaped = item(hit.get("resource") or {})
                if shaped:
                    out.append(shaped)
    return out


def search(user_id: int, criteria: Dict[str, Any], max_results: int) -> Dict[str, Any]:
    query, description = build_query(criteria)
    found = _query(user_id, query, max_results)
    words = _words(criteria.get("text"))[:5]
    if words and len(found) < max_results:
        # Search splits file names on spaces, not on "_": Nimbus_Invoice_NCH-26-0310.pdf is one word to it, so a
        # word at the start of a name is also asked for as filename:word*.
        try:
            seen = {(f["ref"]["d"], f["ref"]["i"]) for f in found}
            extra = _query(user_id, " ".join(f"filename:{w}*" for w in words), max_results)
            found += [f for f in extra if (f["ref"]["d"], f["ref"]["i"]) not in seen]
            found = found[:max_results]
        except ApiError:
            pass
    return {"files": found, "description": description}


# ── folders ──────────────────────────────────────────────────────────────────────────────────

def places(user_id: int) -> List[Dict[str, Any]]:
    """The person's OneDrive and the document libraries of the sites they can open, as folders to start from."""
    out: List[Dict[str, Any]] = []
    try:
        d = _request(user_id, "GET", "/me/drive", {"$select": "id,name,webUrl"})
        if d.get("id"):
            out.append({"name": "My OneDrive", "kind": "folder", "open_url": d.get("webUrl"),
                        "ref": {"d": d["id"], "i": "root", "name": "My OneDrive", "f": True}})
    except ApiError:
        pass  # no OneDrive for this account
    sites = _request(user_id, "GET", "/sites", {"search": "*", "$top": str(MAX_SITES),
                                                "$select": "id,displayName,webUrl"}).get("value") or []
    for s in sites[:MAX_SITES]:
        try:
            drives = _request(user_id, "GET", f"/sites/{s['id']}/drives",
                              {"$select": "id,name,webUrl"}).get("value") or []
        except ApiError:
            continue
        for dr in drives[:MAX_LIBRARIES_PER_SITE]:
            title = f"{s.get('displayName') or 'Site'} / {dr.get('name') or 'Documents'}"
            out.append({"name": title, "kind": "folder", "open_url": dr.get("webUrl"),
                        "ref": {"d": dr["id"], "i": "root", "name": title, "f": True}})
    return out


def children(user_id: int, ref: Dict[str, Any]) -> Dict[str, Any]:
    data = _request(user_id, "GET", f"/drives/{ref['d']}/items/{ref['i']}/children",
                    {"$top": str(FOLDER_PAGE), "$select": _ITEM_FIELDS})
    files = []
    for raw in data.get("value") or []:
        raw.setdefault("parentReference", {}).setdefault("driveId", ref["d"])
        shaped = item(raw)
        if shaped:
            files.append(shaped)
    return {"files": files, "more": bool(data.get("@odata.nextLink"))}


# ── one file ─────────────────────────────────────────────────────────────────────────────────

def download(user_id: int, ref: Dict[str, Any]) -> Tuple[bytes, str]:
    """The file's bytes and name. Raises NotReadable for a folder or a file over the upload limit."""
    meta = _request(user_id, "GET", f"/drives/{ref['d']}/items/{ref['i']}", {"$select": "id,name,size,file,folder"})
    name = meta.get("name") or ref.get("name") or "file"
    if "folder" in meta:
        raise NotReadable("This is a folder, not a file. List its contents instead.")
    size = int(meta.get("size") or 0)
    limit = settings.upload_max_bytes
    if size > limit:
        raise NotReadable(f"This file is {size / 1_048_576:.1f} MB. The limit is {limit // 1_048_576} MB.")
    return _request(user_id, "GET", f"/drives/{ref['d']}/items/{ref['i']}/content", raw=True), name
