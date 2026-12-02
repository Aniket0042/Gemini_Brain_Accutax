"""
tool.py — The agent's inbox tools: list_inbox_documents and read_inbox_document (mail connector plan, phase 1).

They answer "what came in by email this week", "which bills did we receive but never enter", "did the DEWA bill
arrive". Scope is the organizations selected in the chat (agent/tools.ToolContext.scope); the model can only narrow it.
"""
from __future__ import annotations

import datetime as dt
from collections import Counter
from typing import Any, Dict, List, Sequence

from gemini_brain.mail_inbox import documents
from gemini_brain.mail_inbox.documents import InboxUnavailable
from gemini_brain.semantic.catalog import ToolInputError

DEFAULT_DAYS = 30
MAX_DAYS = 400
DEFAULT_LIMIT = 20
MAX_LIMIT = 50
UNAVAILABLE = {"available": False,
               "note": "The Accutax inbox could not be read just now. Tell the user so; never guess what arrived."}

LIST_SPEC = {"toolSpec": {
    "name": "list_inbox_documents",
    "description": (
        "Documents that reached the organization's Accutax inbox (forwarded email, WhatsApp, supplier e-invoices): "
        "bills, bank statements, supplier statements. Each has a state: open (nobody recorded or rejected it), "
        "recorded (a bill was created from it), rejected, archived. Use it for what arrived, and for bills received "
        "but not yet recorded in the books (state open, kind bill). Bill fields (supplier, number, total) are there "
        "only where the document was read by OCR."
    ),
    "inputSchema": {"json": {
        "type": "object",
        "properties": {
            "state": {"type": "string", "enum": ["open", "recorded", "rejected", "archived", "all"],
                      "description": "Default all."},
            "kind": {"type": "string", "enum": list(documents.KINDS) + ["all"], "description": "Default all."},
            "days": {"type": "integer", "description": f"How many days back from today. Default {DEFAULT_DAYS}."},
            "limit": {"type": "integer", "description": f"Most documents to list. Default {DEFAULT_LIMIT}, at most {MAX_LIMIT}."},
        },
    }},
}}

READ_SPEC = {"toolSpec": {
    "name": "read_inbox_document",
    "description": (
        "One inbox document by its document_id from list_inbox_documents: its files, the bill fields and lines the "
        "OCR engine read, whether a bill was recorded from it, and whether a bill with the same number is already in "
        "the books."
    ),
    "inputSchema": {"json": {
        "type": "object",
        "properties": {"document_id": {"type": "integer"}},
        "required": ["document_id"],
    }},
}}

SPECS = (LIST_SPEC, READ_SPEC)
NAMES = frozenset(s["toolSpec"]["name"] for s in SPECS)


def _int(v: Any, default: int, lo: int, hi: int, name: str) -> int:
    if v in (None, ""):
        return default
    try:
        n = int(v)
    except (TypeError, ValueError):
        raise ToolInputError(f"{name} must be a whole number") from None
    return max(lo, min(hi, n))


def _since(days: int) -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=days)


def _mark_recorded_elsewhere(docs: List[Dict[str, Any]]) -> None:
    """Open bills whose number matches a bill already in the books: someone entered it by hand without the inbox."""
    open_bills = [d for d in docs if d["state"] == "open" and d["kind"] == "bill"]
    pairs = [(d["organization_id"], n) for d in open_bills for n in documents.numbers_of(d)]
    if not pairs:
        return
    try:
        found = documents.recorded_numbers(pairs)
    except Exception:  # noqa: BLE001 - the match is a hint; the list stands without it
        return
    for d in open_bills:
        hit = next((found[(d["organization_id"], n)] for n in documents.numbers_of(d) if (d["organization_id"], n) in found), None)
        if hit:
            d["same_number_in_books"] = hit


def run_list(params: Dict[str, Any], *, organization_ids: Sequence[int]) -> Dict[str, Any]:
    state = str(params.get("state") or "all")
    kind = str(params.get("kind") or "all")
    if state not in documents.STATES + ("all",):
        raise ToolInputError(f"state must be one of {list(documents.STATES) + ['all']}")
    if kind not in documents.KINDS + ("all",):
        raise ToolInputError(f"kind must be one of {list(documents.KINDS) + ['all']}")
    days = _int(params.get("days"), DEFAULT_DAYS, 1, MAX_DAYS, "days")
    limit = _int(params.get("limit"), DEFAULT_LIMIT, 1, MAX_LIMIT, "limit")
    try:
        rows, complete = documents.fetch(organization_ids, since=_since(days))
    except InboxUnavailable:
        return dict(UNAVAILABLE)
    docs = [documents.shape(r) for r in rows]
    counts = {"by_state": dict(Counter(d["state"] for d in docs)), "by_kind": dict(Counter(d["kind"] for d in docs))}
    picked = [d for d in docs if (state == "all" or d["state"] == state) and (kind == "all" or d["kind"] == kind)]
    shown = picked[:limit]
    _mark_recorded_elsewhere(shown)
    out = {
        "available": True,
        "period": {"days": days, "from": _since(days).date().isoformat()},
        "documents_in_period": len(docs),
        "counts": counts,
        "matching": len(picked),
        "documents": shown,
    }
    if not complete:
        out["note"] = f"Only the newest {documents.MAX_ROWS} documents of the period were read; counts may be low."
    if len(picked) > len(shown):
        out["more"] = len(picked) - len(shown)
    return out


def run_read(params: Dict[str, Any], *, organization_ids: Sequence[int]) -> Dict[str, Any]:
    try:
        doc_id = int(params.get("document_id"))
    except (TypeError, ValueError):
        raise ToolInputError("document_id must be a document id from list_inbox_documents") from None
    try:
        rows, _ = documents.fetch(organization_ids, since=dt.datetime(2000, 1, 1, tzinfo=dt.timezone.utc),
                                  document_ids=[doc_id], limit=1)
    except InboxUnavailable:
        return dict(UNAVAILABLE)
    if not rows:  # not there, or another organization's: the same answer, so nothing leaks
        raise ToolInputError("No inbox document with that id in the selected organizations")
    doc = documents.shape(rows[0], with_items=True)
    _mark_recorded_elsewhere([doc])
    return {"available": True, "document": doc}
