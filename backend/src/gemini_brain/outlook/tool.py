"""
tool.py — The agent's Outlook tools: outlook_search_mail, outlook_read_mail and outlook_read_attachment (read only).

They mirror gmail/tool.py and share its file reading: an attachment is read by the same reader as a file attached in
chat, several per call, each file its own document, with bill totals added in code. Offered only to a person who
connected their own Outlook, never to an outside AI host. Email text is returned marked as untrusted.

Search takes fields instead of one query string, because Outlook's search words differ from Gmail's: the code turns
them into Graph's KQL $search or $filter (client.build_query).
"""
from __future__ import annotations

import logging
import re
from typing import Any, Dict

from gemini_brain.gmail import tool as gmail_tool
from gemini_brain.outlook import client, oauth
from gemini_brain.semantic.catalog import ToolInputError

logger = logging.getLogger("gemini_brain.outlook.tool")

DEFAULT_RESULTS = gmail_tool.DEFAULT_RESULTS
MAX_RESULTS = gmail_tool.MAX_RESULTS
BODY_CHARS = gmail_tool.BODY_CHARS
MAX_PER_CALL = gmail_tool.MAX_PER_CALL
_ID = re.compile(r"^[A-Za-z0-9_\-=+/]{8,500}$")

#: The search fields every Outlook tool that finds emails takes (search, organize, ZIP).
CRITERIA = {
    "text": {"type": "string", "description": "Words to find anywhere in the email (subject, body, attachment names)."},
    "from": {"type": "string", "description": "Sender name, address or domain, for example 'dewa.gov.ae'."},
    "subject": {"type": "string", "description": "Words in the subject."},
    "has_attachments": {"type": "boolean"},
    "newer_than_days": {"type": "integer", "description": "Received in the last N days ('last month' = 30)."},
    "after": {"type": "string", "description": "Received on or after this date, YYYY-MM-DD."},
    "before": {"type": "string", "description": "Received before this date, YYYY-MM-DD."},
    "folder": {"type": "string", "description": "Only this folder: Inbox, Archive, or the person's own folder name."},
    "category": {"type": "string", "description": "Only emails with this Outlook category."},
    "unread": {"type": "boolean", "description": "Only unread emails."},
}
CRITERIA_KEYS = tuple(CRITERIA)

SEARCH_SPEC = {"toolSpec": {
    "name": "outlook_search_mail",
    "description": (
        "Search the person's own connected Outlook mailbox (read only). Use the fields, not Gmail words: for bills in "
        "the last week, has_attachments true and newer_than_days 7; add no words like invoice unless the person "
        "named them, because many bills never say it. Returns each email's message_id, sender name and domain, "
        "subject, date, snippet, categories and its attachments. Use outlook_* tools for Outlook, and the Gmail tools "
        "only for Gmail."
    ),
    "inputSchema": {"json": {
        "type": "object",
        "properties": {**CRITERIA,
                       "max_results": {"type": "integer", "description": f"Default {DEFAULT_RESULTS}, at most {MAX_RESULTS}."}},
    }},
}}

READ_SPEC = {"toolSpec": {
    "name": "outlook_read_mail",
    "description": "One Outlook email from outlook_search_mail, by message_id: sender, subject, date, attachments and "
                   "the body text.",
    "inputSchema": {"json": {
        "type": "object",
        "properties": {"message_id": {"type": "string"}},
        "required": ["message_id"],
    }},
}}

ATTACHMENT_SPEC = {"toolSpec": {
    "name": "outlook_read_attachment",
    "description": (
        "Read attachments of an Outlook email (PDF, image, Word, Excel or CSV) the way a file attached in chat is "
        "read: for a bill, the supplier, number, date, due date, totals, VAT and lines; for a statement, its lines. "
        "Give the message_id and the attachment numbers from outlook_search_mail or outlook_read_mail. One email with "
        f"several invoices: read them together in one call (up to {MAX_PER_CALL}); each file is its own document. "
        "For their total, copy 'combined'; never add the bills up yourself. Files left unread are listed in "
        "not_read: call again for those."
    ),
    "inputSchema": {"json": {
        "type": "object",
        "properties": {
            "message_id": {"type": "string"},
            "attachments": {"type": "array", "items": {"type": "integer"},
                            "description": f"Attachment numbers (1, 2, 3…), at most {MAX_PER_CALL} per call."},
            "filename": {"type": "string", "description": "Instead of numbers: one attachment's filename."},
        },
        "required": ["message_id"],
    }},
}}

SPECS = (SEARCH_SPEC, READ_SPEC, ATTACHMENT_SPEC)
NAMES = frozenset(s["toolSpec"]["name"] for s in SPECS)


def offered(ctx: Any) -> bool:
    from gemini_brain import outlook
    from gemini_brain.outlook import store
    return outlook.enabled() and ctx.user_id is not None and not ctx.compact_law and store.connected(ctx.user_id)


def message_id(raw: Any) -> str:
    mid = str(raw or "").strip()
    if not _ID.match(mid):
        raise ToolInputError("message_id must be an id from outlook_search_mail")
    return mid


def criteria(params: Dict[str, Any]) -> Dict[str, Any]:
    return {k: params.get(k) for k in CRITERIA_KEYS if params.get(k) not in (None, "")}


def search(params: Dict[str, Any], ctx: Any) -> Dict[str, Any]:
    try:
        n = int(params.get("max_results") or DEFAULT_RESULTS)
    except (TypeError, ValueError):
        raise ToolInputError("max_results must be a whole number") from None
    n = max(1, min(MAX_RESULTS, n))
    found = client.search(ctx.user_id, criteria(params), n)
    return {"search": found["description"], "count": len(found["messages"]), "messages": found["messages"]}


def read(params: Dict[str, Any], ctx: Any) -> Dict[str, Any]:
    mid = message_id(params.get("message_id"))
    m = client.message(ctx.user_id, mid)
    body = m.pop("_body", "") or ""
    m["body"] = {"untrusted": gmail_tool.UNTRUSTED, "text": body[:BODY_CHARS], "total_characters": len(body),
                 "cut": len(body) > BODY_CHARS}
    return m


def _read_one(mid: str, att: Dict[str, Any], ctx: Any, max_rows: int) -> Dict[str, Any]:
    content = client.attachment_bytes(ctx.user_id, mid, att["attachment_id"])
    return gmail_tool.read_file_bytes(content, att, ctx, max_rows)


def read_attachment(params: Dict[str, Any], ctx: Any) -> Dict[str, Any]:
    mid = message_id(params.get("message_id"))
    m = client.message(ctx.user_id, mid)
    return gmail_tool.read_chosen(mid, m["attachments"], params, ctx, _read_one)


RUNNERS = {"outlook_search_mail": search, "outlook_read_mail": read, "outlook_read_attachment": read_attachment}


def run(name: str, params: Dict[str, Any], ctx: Any) -> Dict[str, Any]:
    try:
        return RUNNERS[name](params, ctx)
    except oauth.OutlookAuthError as e:
        return {"error": f"{e.message} Tell the person this."}
    except client.OutlookApiError as e:
        if e.status in (400, 404):
            raise ToolInputError(e.message) from None
        logger.warning("outlook: %s failed: %s", name, e.message)
        return {"error": "Outlook could not be reached just now. Tell the person; never guess what the mailbox holds."}
