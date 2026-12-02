"""
client.py — The few Gmail API calls the agent needs: search, one message, one attachment; and, for the actions the
person confirms on a card (gmail/actions.py), save a draft, list and create labels, and change labels on messages.
There is no send and no delete call here.

Messages are turned into plain dicts here: who sent it, subject, date, the plain text of the body (HTML is reduced to
text) and the list of attachments. Nothing is cached or kept.
"""
from __future__ import annotations

import base64
import html
import re
from email.utils import parseaddr, parsedate_to_datetime
from typing import Any, Dict, List, Optional

import requests

from gemini_brain.gmail import oauth

API = "https://gmail.googleapis.com/gmail/v1/users/me"
HTTP_TIMEOUT = 20


class GmailApiError(Exception):
    def __init__(self, message: str, status: int = 0):
        super().__init__(message)
        self.message = message
        self.status = status


def _get(user_id: int, path: str, params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    token = oauth.access_token(user_id)
    res = requests.get(API + path, params=params or {}, headers={"Authorization": f"Bearer {token}"},
                       timeout=HTTP_TIMEOUT)
    if res.status_code == 404:
        raise GmailApiError("That email or attachment was not found in the mailbox.", 404)
    if res.status_code in (401, 403):
        raise oauth.GmailAuthError("Gmail refused access. Connect Gmail again.")
    if res.status_code != 200:
        raise GmailApiError(f"Gmail answered {res.status_code}.", res.status_code)
    return res.json()


def _call(user_id: int, method: str, path: str, body: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """A POST to Gmail (drafts, labels). Same errors as _get."""
    token = oauth.access_token(user_id)
    res = requests.request(method, API + path, json=body or {}, headers={"Authorization": f"Bearer {token}"},
                           timeout=HTTP_TIMEOUT)
    if res.status_code == 404:
        raise GmailApiError("That email was not found in the mailbox.", 404)
    if res.status_code in (401, 403):
        raise oauth.GmailAuthError("Gmail refused the change. Connect Gmail again and allow drafts and labels.")
    if res.status_code not in (200, 204):
        raise GmailApiError(f"Gmail answered {res.status_code}.", res.status_code)
    try:
        return res.json() if res.content else {}
    except ValueError:
        return {}


def _b64(data: str) -> bytes:
    return base64.urlsafe_b64decode((data or "") + "=" * (-len(data or "") % 4))


def _headers(payload: Dict[str, Any]) -> Dict[str, str]:
    return {h.get("name", "").lower(): h.get("value", "") for h in payload.get("headers") or []}


def html_to_text(s: str) -> str:
    s = re.sub(r"(?is)<(script|style|head)[^>]*>.*?</\1>", " ", s)
    s = re.sub(r"(?i)<br\s*/?>|</(p|div|tr|li|h\d)>", "\n", s)
    s = re.sub(r"<[^>]+>", " ", s)
    s = html.unescape(s)
    s = re.sub(r"[ \t\r\f\v]+", " ", s)
    s = re.sub(r" *\n *", "\n", s)
    return re.sub(r"\n\s*\n+", "\n\n", s).strip()


def _inline_image(part: Dict[str, Any], mime: str) -> bool:
    """A picture shown inside the email body (a logo, a signature banner), not a document sent with it: an image
    part with a Content-ID that is not marked as an attachment."""
    if not mime.startswith("image/"):
        return False
    h = _headers(part)
    return bool(h.get("content-id")) and not h.get("content-disposition", "").strip().lower().startswith("attachment")


def _walk(part: Dict[str, Any], texts: List[str], htmls: List[str], files: List[Dict[str, Any]]) -> None:
    mime = (part.get("mimeType") or "").lower()
    body = part.get("body") or {}
    name = part.get("filename") or ""
    if name and body.get("attachmentId"):
        if not _inline_image(part, mime):
            # number: 1, 2, 3… in the email's order, so two files with the same name can still be told apart
            files.append({"number": len(files) + 1, "attachment_id": body["attachmentId"], "filename": name,
                          "mime_type": mime, "size_bytes": int(body.get("size") or 0)})
    elif mime == "text/plain" and body.get("data"):
        texts.append(_b64(body["data"]).decode("utf-8", "replace"))
    elif mime == "text/html" and body.get("data"):
        htmls.append(_b64(body["data"]).decode("utf-8", "replace"))
    for p in part.get("parts") or []:
        _walk(p, texts, htmls, files)


def sender(value: str) -> Dict[str, Optional[str]]:
    """The sender's display name and domain; never the full address."""
    name, addr = parseaddr(value or "")
    domain = addr.split("@", 1)[1].lower() if "@" in addr else None
    return {"name": name.strip() or None, "domain": domain}


def _date(value: str, internal: Any) -> Optional[str]:
    try:
        return parsedate_to_datetime(value).isoformat()
    except Exception:  # noqa: BLE001
        pass
    try:
        import datetime as dt
        return dt.datetime.fromtimestamp(int(internal) / 1000, dt.timezone.utc).isoformat()
    except Exception:  # noqa: BLE001
        return None


def summary(msg: Dict[str, Any]) -> Dict[str, Any]:
    payload = msg.get("payload") or {}
    h = _headers(payload)
    texts: List[str] = []
    htmls: List[str] = []
    files: List[Dict[str, Any]] = []
    _walk(payload, texts, htmls, files)
    return {
        "message_id": msg.get("id"),
        "thread_id": msg.get("threadId"),
        "from": sender(h.get("from", "")),
        "subject": (h.get("subject") or "")[:300],
        "date": _date(h.get("date", ""), msg.get("internalDate")),
        "snippet": html.unescape(msg.get("snippet") or "")[:240],
        "labels": [lab for lab in msg.get("labelIds") or [] if lab in ("INBOX", "UNREAD", "IMPORTANT", "SENT")],
        "attachments": files,
        "_body": "\n\n".join(texts) if texts else html_to_text("\n".join(htmls)),
    }


def search(user_id: int, query: str, max_results: int) -> Dict[str, Any]:
    listed = _get(user_id, "/messages", {"q": query, "maxResults": max_results})
    out = []
    for m in listed.get("messages") or []:
        msg = _get(user_id, f"/messages/{m['id']}", {"format": "full"})
        s = summary(msg)
        s.pop("_body", None)
        out.append(s)
    return {"messages": out, "estimated_total": listed.get("resultSizeEstimate")}


def message(user_id: int, message_id: str) -> Dict[str, Any]:
    return summary(_get(user_id, f"/messages/{message_id}", {"format": "full"}))


def attachment_bytes(user_id: int, message_id: str, attachment_id: str) -> bytes:
    return _b64(_get(user_id, f"/messages/{message_id}/attachments/{attachment_id}").get("data") or "")


def reply_details(user_id: int, message_id: str) -> Dict[str, Any]:
    """What a reply needs from the original email: the thread, the address to answer (Reply-To, else From), the
    subject and the Message-ID / References headers. Kept out of what the model sees."""
    msg = _get(user_id, f"/messages/{message_id}",
               {"format": "metadata", "metadataHeaders": ["From", "Reply-To", "Subject", "Message-ID", "References"]})
    h = _headers(msg.get("payload") or {})
    _, addr = parseaddr(h.get("reply-to") or h.get("from") or "")
    return {"thread_id": msg.get("threadId"), "to": addr, "subject": h.get("subject") or "",
            "message_id_header": h.get("message-id") or "", "references": h.get("references") or ""}


def create_draft(user_id: int, raw: bytes, thread_id: Optional[str] = None) -> Dict[str, Any]:
    message: Dict[str, Any] = {"raw": base64.urlsafe_b64encode(raw).decode()}
    if thread_id:
        message["threadId"] = thread_id
    return _call(user_id, "POST", "/drafts", {"message": message})


def labels(user_id: int) -> List[Dict[str, Any]]:
    return _get(user_id, "/labels").get("labels") or []


def create_label(user_id: int, name: str) -> Dict[str, Any]:
    return _call(user_id, "POST", "/labels", {"name": name, "labelListVisibility": "labelShow",
                                              "messageListVisibility": "show"})


def modify(user_id: int, message_ids: List[str], add: List[str], remove: List[str]) -> None:
    _call(user_id, "POST", "/messages/batchModify",
          {"ids": message_ids, "addLabelIds": add, "removeLabelIds": remove})
