"""
client.py — The Microsoft Graph calls the agent needs for Outlook: search, one message, one attachment; and, for the
actions the person confirms on a card (outlook/actions.py), save a draft or a reply draft, find or make a folder,
set categories, read / unread and flags, and move a message to a folder. There is no send and no delete call here.

Messages come back in the same plain shape as gmail/client.py, so the tools and the card treat both mailboxes alike:
sender name and domain (never the full address), subject, date, a snippet, the attachments numbered 1, 2, 3 and the
body as plain text. Ids are Graph's immutable ids (header Prefer: IdType="ImmutableId"), so a message keeps its id
when it is moved to another folder.
"""
from __future__ import annotations

import datetime as dt
import re
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote

import requests

from gemini_brain.gmail.client import sender
from gemini_brain.outlook import oauth

API = "https://graph.microsoft.com/v1.0/me"
HTTP_TIMEOUT = 20
PREFER = 'IdType="ImmutableId", outlook.body-content-type="text"'
_SELECT = ("id,conversationId,subject,from,receivedDateTime,bodyPreview,hasAttachments,isRead,categories,"
           "parentFolderId,flag,internetMessageId")
#: Folders a person names that Outlook knows by a fixed name. Deleted items and junk are never a destination.
WELL_KNOWN = {"inbox": "inbox", "archive": "archive", "drafts": "drafts", "sent": "sentitems",
              "sent items": "sentitems", "sentitems": "sentitems", "deleted items": "deleteditems",
              "deleteditems": "deleteditems", "trash": "deleteditems", "junk": "junkemail", "junk email": "junkemail",
              "junkemail": "junkemail", "spam": "junkemail", "outbox": "outbox"}
FORBIDDEN_FOLDERS = frozenset({"deleteditems", "junkemail", "drafts", "sentitems", "outbox"})


class OutlookApiError(Exception):
    def __init__(self, message: str, status: int = 0):
        super().__init__(message)
        self.message = message
        self.status = status


def _q(message_id: str) -> str:
    return quote(message_id, safe="")


def _request(user_id: int, method: str, path: str, params: Optional[Dict[str, Any]] = None,
             body: Optional[Dict[str, Any]] = None, raw: bool = False, extra_headers: Optional[Dict[str, str]] = None):
    token = oauth.access_token(user_id)
    headers = {"Authorization": f"Bearer {token}", "Prefer": PREFER, **(extra_headers or {})}
    res = requests.request(method, API + path, params=params or None, json=body, headers=headers,
                           timeout=HTTP_TIMEOUT)
    if res.status_code == 404:
        raise OutlookApiError("That email, attachment or folder was not found in the mailbox.", 404)
    if res.status_code in (401, 403):
        raise oauth.OutlookAuthError("Outlook refused access. Connect Outlook again.")
    if res.status_code not in (200, 201, 202, 204):
        detail = ""
        try:
            detail = (res.json().get("error") or {}).get("code") or ""
        except ValueError:
            pass
        raise OutlookApiError(f"Outlook answered {res.status_code}{' ' + detail if detail else ''}.", res.status_code)
    if raw:
        return res.content
    try:
        return res.json() if res.content else {}
    except ValueError:
        return {}


# ── turning Graph messages into the shared shape ─────────────────────────────────────────────

def _attachments(items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for a in items or []:
        if a.get("@odata.type") not in (None, "#microsoft.graph.fileAttachment"):
            continue  # an attached email or a cloud link: not a file to read
        mime = (a.get("contentType") or "").lower()
        if a.get("isInline") and mime.startswith("image/"):
            continue  # a logo or banner inside the body
        out.append({"number": len(out) + 1, "attachment_id": a.get("id"), "filename": a.get("name") or "file",
                    "mime_type": mime, "size_bytes": int(a.get("size") or 0)})
    return out


def summary(msg: Dict[str, Any], attachments: Optional[List[Dict[str, Any]]] = None,
            body: Optional[str] = None) -> Dict[str, Any]:
    who = ((msg.get("from") or {}).get("emailAddress") or {})
    out = {
        "message_id": msg.get("id"),
        "thread_id": msg.get("conversationId"),
        "from": sender(f"{who.get('name') or ''} <{who.get('address') or ''}>"),
        "subject": (msg.get("subject") or "")[:300],
        "date": msg.get("receivedDateTime"),
        "snippet": (msg.get("bodyPreview") or "")[:240],
        "unread": msg.get("isRead") is False,
        "categories": list(msg.get("categories") or []),
        "flagged": ((msg.get("flag") or {}).get("flagStatus") == "flagged"),
        "attachments": attachments or [],
    }
    if body is not None:
        out["_body"] = body
    return out


def _attachment_list(user_id: int, message_id: str) -> List[Dict[str, Any]]:
    got = _request(user_id, "GET", f"/messages/{_q(message_id)}/attachments",
                   {"$select": "id,name,contentType,size,isInline"})
    return _attachments(got.get("value") or [])


# ── search ───────────────────────────────────────────────────────────────────

def _day(value: Any) -> Optional[str]:
    s = str(value or "").strip()[:10]
    try:
        return dt.date.fromisoformat(s).isoformat()
    except ValueError:
        return None


def _kql_value(text: str) -> str:
    """A value inside KQL: quoted when it has spaces; quotes and backslashes taken out."""
    s = re.sub(r'["\\]', " ", str(text or "")).strip()
    return f'"{s}"' if re.search(r"\s", s) else s


def build_query(criteria: Dict[str, Any], today: Optional[dt.date] = None) -> Tuple[Dict[str, str], str]:
    """Graph query parameters for the search criteria, and a short description for the card.

    With words, a sender or a subject the search is KQL ($search: any folder, newest first). Otherwise it is a
    $filter on the received date, attachments, read state and category, newest first. Graph allows only one of the two.
    """
    today = today or dt.date.today()
    text = re.sub(r'["\\]', " ", str(criteria.get("text") or "")).strip()[:200]
    sender_ = str(criteria.get("from") or "").strip()[:200]
    subject = str(criteria.get("subject") or "").strip()[:200]
    after = _day(criteria.get("after"))
    before = _day(criteria.get("before"))
    days = criteria.get("newer_than_days")
    if days not in (None, ""):
        try:
            days = max(1, min(3650, int(days)))
        except (TypeError, ValueError):
            days = None
        if days:
            after = max(filter(None, [after, (today - dt.timedelta(days=days)).isoformat()]))
    attach = criteria.get("has_attachments") is True
    unread = criteria.get("unread") is True
    category = str(criteria.get("category") or "").strip()[:100]

    said: List[str] = []
    if text:
        said.append(f'words "{text}"')
    if sender_:
        said.append(f"from {sender_}")
    if subject:
        said.append(f'subject "{subject}"')
    if attach:
        said.append("with attachments")
    if after:
        said.append(f"since {after}")
    if before:
        said.append(f"before {before}")
    if unread:
        said.append("unread")
    if category:
        said.append(f"category {category}")
    description = ", ".join(said) or "newest"

    if text or sender_ or subject:
        parts = []
        if text:
            parts.append(text)
        if sender_:
            parts.append(f"from:{_kql_value(sender_)}")
        if subject:
            parts.append(f"subject:{_kql_value(subject)}")
        if attach:
            parts.append("hasAttachments:true")
        if after:
            parts.append(f"received>={after}")
        if before:
            parts.append(f"received<{before}")
        if unread:
            parts.append("isRead:false")
        if category:
            parts.append(f"category:{_kql_value(category)}")
        kql = " AND ".join(parts).replace('"', '\\"')
        return {"$search": f'"{kql}"'}, description

    # receivedDateTime first in the filter, so it may also order the results (a Graph rule).
    filters = [f"receivedDateTime ge {after or '1900-01-01'}T00:00:00Z"]
    if before:
        filters.append(f"receivedDateTime lt {before}T00:00:00Z")
    if attach:
        filters.append("hasAttachments eq true")
    if unread:
        filters.append("isRead eq false")
    if category:
        filters.append("categories/any(c:c eq '" + category.replace("'", "''") + "')")
    return {"$filter": " and ".join(filters), "$orderby": "receivedDateTime desc"}, description


#: Outlook's search does not split attachment names on "_" (Nimbus_Invoice_NCH-26-0310.pdf is one word to it), so
#: words found only in a file name are matched here, over the recent emails with files.
FILE_NAME_DAYS = 90
FILE_NAME_SCAN = 50


def _words(text: str) -> List[str]:
    return [w for w in re.split(r"[^0-9a-z]+", str(text or "").lower()) if w]


def _by_file_name(user_id: int, criteria: Dict[str, Any], path: str, seen: set) -> List[Dict[str, Any]]:
    """Recent emails with files whose file names (with the subject and sender name) hold every word of the text."""
    words = _words(criteria.get("text"))
    if not words or criteria.get("from") or criteria.get("subject"):
        return []
    rest = {k: v for k, v in criteria.items() if k not in ("text", "folder")}
    if not (_day(rest.get("after")) or rest.get("newer_than_days")):
        rest["newer_than_days"] = FILE_NAME_DAYS
    params, _ = build_query({**rest, "has_attachments": True})
    params.update({"$top": str(FILE_NAME_SCAN), "$select": _SELECT,
                   "$expand": "attachments($select=name,isInline,contentType)"})
    out = []
    for m in _request(user_id, "GET", path, params).get("value") or []:
        if (m.get("internetMessageId") or m.get("id")) in seen:
            continue  # $search gives regular ids and $filter immutable ones: the same email is matched by its header id
        who = ((m.get("from") or {}).get("emailAddress") or {}).get("name") or ""
        have = set(_words(" ".join([a.get("name") or "" for a in m.get("attachments") or []]
                                   + [m.get("subject") or "", who])))
        if all(w in have for w in words):
            m.pop("attachments", None)
            out.append(m)
    return out


def search(user_id: int, criteria: Dict[str, Any], max_results: int) -> Dict[str, Any]:
    params, description = build_query(criteria)
    params.update({"$top": str(max_results), "$select": _SELECT})
    path = "/messages"
    folder = str(criteria.get("folder") or "").strip()
    if folder:
        fid = folder_id(user_id, folder, create=False)
        if fid is None:
            return {"messages": [], "description": f"{description}, folder {folder} (not found)"}
        path = f"/mailFolders/{_q(fid)}/messages"
        description += f", folder {folder}"
    found = _request(user_id, "GET", path, params).get("value") or []
    if criteria.get("text") and len(found) < max_results:
        extra = _by_file_name(user_id, criteria, path, {m.get("internetMessageId") or m.get("id") for m in found})
        if extra:
            found = (found + extra)[:max_results]
            description += ", or in attachment names"
    with_files = [m for m in found if m.get("hasAttachments")]
    lists: Dict[str, List[Dict[str, Any]]] = {}
    if with_files:
        with ThreadPoolExecutor(max_workers=min(6, len(with_files))) as pool:
            for m, files in zip(with_files, pool.map(lambda m: _attachment_list(user_id, m["id"]), with_files)):
                lists[m["id"]] = files
    return {"messages": [summary(m, lists.get(m["id"])) for m in found], "description": description}


def message(user_id: int, message_id: str) -> Dict[str, Any]:
    msg = _request(user_id, "GET", f"/messages/{_q(message_id)}", {"$select": _SELECT + ",body"})
    files = _attachment_list(user_id, message_id) if msg.get("hasAttachments") else []
    return summary(msg, files, body=((msg.get("body") or {}).get("content") or ""))


def attachment_bytes(user_id: int, message_id: str, attachment_id: str) -> bytes:
    return _request(user_id, "GET", f"/messages/{_q(message_id)}/attachments/{_q(attachment_id)}/$value", raw=True)


def reply_details(user_id: int, message_id: str) -> Dict[str, Any]:
    """Who a reply goes to (Reply-To, else From) and the subject: for the card only, kept out of what the model sees."""
    msg = _request(user_id, "GET", f"/messages/{_q(message_id)}", {"$select": "subject,from,replyTo,conversationId"})
    reply_to = [r.get("emailAddress") or {} for r in msg.get("replyTo") or []]
    addr = (reply_to[0] if reply_to else ((msg.get("from") or {}).get("emailAddress") or {})).get("address") or ""
    return {"thread_id": msg.get("conversationId"), "to": addr, "subject": msg.get("subject") or ""}


# ── drafts ───────────────────────────────────────────────────────────────────

def _recipients(addresses: List[str]) -> List[Dict[str, Any]]:
    return [{"emailAddress": {"address": a}} for a in addresses]


def create_draft(user_id: int, to: List[str], cc: List[str], subject: str, body: str) -> Dict[str, Any]:
    """A new message in Drafts (POST /me/messages never sends)."""
    return _request(user_id, "POST", "/messages", body={
        "subject": subject, "body": {"contentType": "Text", "content": body},
        "toRecipients": _recipients(to), "ccRecipients": _recipients(cc)})


def create_reply_draft(user_id: int, message_id: str, body: str, cc: List[str]) -> Dict[str, Any]:
    """A reply in Drafts, in the original's conversation, addressed by Outlook to the sender (createReply never
    sends). The text goes above the quoted original."""
    draft = _request(user_id, "POST", f"/messages/{_q(message_id)}/createReply", body={"comment": body})
    if cc and draft.get("id"):
        _request(user_id, "PATCH", f"/messages/{_q(draft['id'])}", body={"ccRecipients": _recipients(cc)})
    return draft


# ── folders, categories, read state, flags ─────────────────────────────────────

def well_known(name: str) -> Optional[str]:
    return WELL_KNOWN.get(re.sub(r"\s+", " ", (name or "").strip().lower()))


def _child(user_id: int, parent: Optional[str], name: str) -> Optional[str]:
    path = f"/mailFolders/{_q(parent)}/childFolders" if parent else "/mailFolders"
    safe = name.replace("'", "''")
    got = _request(user_id, "GET", path, {"$filter": f"displayName eq '{safe}'", "$select": "id,displayName",
                                          "includeHiddenFolders": "false"})
    hit = next((f for f in got.get("value") or [] if (f.get("displayName") or "").lower() == name.lower()), None)
    return hit.get("id") if hit else None


def folder_id(user_id: int, name: str, create: bool) -> Optional[str]:
    """The id of a folder named by the person: a well-known one (Inbox, Archive), or a path of their own folders
    ("Bills/2026", made when `create`). None when it does not exist and is not to be made."""
    known = well_known(name)
    if known:
        return _request(user_id, "GET", f"/mailFolders/{known}", {"$select": "id"}).get("id")
    parent: Optional[str] = None
    for part in [p.strip() for p in str(name or "").split("/") if p.strip()]:
        found = _child(user_id, parent, part)
        if found is None:
            if not create:
                return None
            path = f"/mailFolders/{_q(parent)}/childFolders" if parent else "/mailFolders"
            found = _request(user_id, "POST", path, body={"displayName": part}).get("id")
        parent = found
    return parent


def forbidden_ids(user_id: int) -> List[str]:
    """Ids of the folders mail is never moved into (deleted items, junk, drafts, sent, outbox)."""
    out = []
    for name in FORBIDDEN_FOLDERS:
        try:
            out.append(_request(user_id, "GET", f"/mailFolders/{name}", {"$select": "id"}).get("id"))
        except OutlookApiError:
            pass
    return [i for i in out if i]


def categories_of(user_id: int, message_id: str) -> List[str]:
    got = _request(user_id, "GET", f"/messages/{_q(message_id)}", {"$select": "categories"})
    return list(got.get("categories") or [])


def update(user_id: int, message_id: str, changes: Dict[str, Any]) -> None:
    _request(user_id, "PATCH", f"/messages/{_q(message_id)}", body=changes)


def move(user_id: int, message_id: str, destination_id: str) -> Dict[str, Any]:
    return _request(user_id, "POST", f"/messages/{_q(message_id)}/move", body={"destinationId": destination_id})


def ensure_categories(user_id: int, names: List[str]) -> None:
    """Add new category names to the person's category list, so Outlook shows them with a colour. Best effort: a
    message keeps a category that is not on the list."""
    try:
        have = {(c.get("displayName") or "").lower()
                for c in _request(user_id, "GET", "/outlook/masterCategories").get("value") or []}
        for i, name in enumerate(n for n in names if n.lower() not in have):
            _request(user_id, "POST", "/outlook/masterCategories",
                     body={"displayName": name, "color": f"preset{(len(have) + i) % 25}"})
    except (OutlookApiError, oauth.OutlookAuthError):
        pass
