"""
documents.py — Read inbox documents for a set of organizations and describe each one the same way for the agent tools
and the AP bot (mail connector plan, phase 1).

A document is one email_uploads row with its attachments. Each gets:
  kind   bill | bank_statement | supplier_statement | duplicate | forwarding_confirmation | no_file
  state  open (nobody has recorded or rejected it) | recorded | rejected | archived
and, per attachment, the bill's fields when the OCR engine has read it.

Privacy: the sender is given as its domain only, never the full address or phone number; the email body is not read.
Supplier names in OCR fields go to the model through the request's masking like any other tool result.
"""
from __future__ import annotations

import datetime as dt
import json
import logging
import re
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from gemini_brain.config.settings import settings
from gemini_brain.db import connection

logger = logging.getLogger("gemini_brain.mail_inbox.documents")

KINDS = ("bill", "bank_statement", "supplier_statement", "duplicate", "forwarding_confirmation", "no_file")
STATES = ("open", "recorded", "rejected", "archived")
#: Most rows one read takes; a window with more is reported as incomplete.
MAX_ROWS = 500
#: Most lines of a bill read_inbox_document returns.
MAX_ITEMS = 30
SUBJECT_CHARS = 160

_SQL = """
SELECT u.id, u.organization_id, u.channel, u.sender_email, u.subject, u.status, u.expense_id, u.metadata,
       u.archived_at, u.reviewed_at, COALESCE(u.received_at, u.created_at) AS received_at,
       COALESCE((SELECT json_agg(json_build_object(
                    'id', a.id, 'filename', a.original_filename, 'mime_type', a.mime_type, 'doc_type', a.doc_type,
                    'ocr_status', a.ocr_status, 'ocr_result', a.ocr_result, 'expense_id', a.expense_id) ORDER BY a.id)
                 FROM public.email_attachments a WHERE a.email_upload_id = u.id), '[]'::json) AS attachments
FROM   public.email_uploads u
WHERE  u.organization_id = ANY(%s)
  AND  u.deleted_at IS NULL
  AND  COALESCE(u.received_at, u.created_at) >= %s
  {extra}
ORDER  BY COALESCE(u.received_at, u.created_at) DESC, u.id DESC
LIMIT  %s
"""


def _scope(cur: Any, org_id: int) -> None:
    """Name the company in app.current_org for the row-level security on email_uploads and expense. SET LOCAL lasts
    until the end of this transaction; the next call replaces it."""
    cur.execute("SET LOCAL app.current_org = %s;", (str(int(org_id)),))


class InboxUnavailable(Exception):
    """The inbox tables could not be read (not in this database, or the database did not answer)."""


def _json(v: Any) -> Any:
    if isinstance(v, (str, bytes)):
        try:
            return json.loads(v)
        except ValueError:
            return None
    return v


def _num(v: Any) -> Optional[float]:
    try:
        return None if v in (None, "", "N/A") else round(float(str(v).replace(",", "")), 2)
    except (TypeError, ValueError):
        return None


def _text(v: Any, limit: int = 120) -> Optional[str]:
    s = str(v).strip() if v not in (None, "") else ""
    return s[:limit] if s and s.upper() != "N/A" else None


def normalize_number(v: Any) -> Optional[str]:
    """A bill number without spaces, dashes or case, for matching ('INV-1042' and 'inv 1042' are the same)."""
    s = re.sub(r"[^A-Za-z0-9]", "", str(v or "")).lower()
    return s or None


def fields_from_ocr(res: Any) -> Optional[Dict[str, Any]]:
    """The bill's fields from an OCR engine result (the keys the Accutax inbox reads, services/ocrMapping.js)."""
    res = _json(res)
    if not isinstance(res, dict) or not res:
        return None
    out = {
        "supplier": _text(res.get("vendorName") or res.get("vendor_name")),
        "supplier_trn": _text(res.get("trn") or res.get("vendorTaxId") or res.get("vendor_tax_id"), 32),
        "number": _text(res.get("invoiceNumber") or res.get("invoice_number") or res.get("billNumber")
                        or res.get("receiptNumber"), 64),
        "date": _text(res.get("date"), 32),
        "currency": _text(res.get("currency"), 8),
        "subtotal": _num(res.get("subtotal")),
        "vat": _num(res.get("taxTotal", res.get("tax_total"))),
        "total": _num(res.get("grandTotal", res.get("grand_total"))),
    }
    return out if any(v is not None for v in out.values()) else None


def ocr_items(res: Any, limit: int = MAX_ITEMS) -> List[Dict[str, Any]]:
    res = _json(res)
    items = res.get("items") if isinstance(res, dict) else None
    out = []
    for it in (items if isinstance(items, list) else [])[:limit]:
        if not isinstance(it, dict):
            continue
        out.append({"description": _text(it.get("description"), 160),
                    "quantity": _num(it.get("quantity")),
                    "unit_price": _num(it.get("unitPrice", it.get("unit_price"))),
                    "total": _num(it.get("total"))})
    return out


def sender_domain(row: Dict[str, Any]) -> Optional[str]:
    if row.get("channel") == "WHATSAPP":
        return None
    m = re.search(r"@([A-Za-z0-9.-]+)", str(row.get("sender_email") or ""))
    return m.group(1).lower() if m else None


def kind_of(meta: Dict[str, Any], attachments: Sequence[Dict[str, Any]]) -> str:
    if meta.get("forwarding_confirmation"):
        return "forwarding_confirmation"
    if meta.get("document_kind") in ("bank_statement", "supplier_statement"):
        return meta["document_kind"]
    if not attachments:
        return "no_file" if meta.get("channel") != "EINVOICE" else "bill"
    dupes = meta.get("duplicate_of") if isinstance(meta.get("duplicate_of"), list) else []
    if dupes and len(dupes) >= len(attachments):
        return "duplicate"
    return "bill"


def state_of(row: Dict[str, Any], meta: Dict[str, Any], attachments: Sequence[Dict[str, Any]]) -> str:
    if row.get("status") == "rejected":
        return "rejected"
    if row.get("expense_id") or meta.get("created_as") or any(a.get("expense_id") for a in attachments):
        return "recorded"
    if row.get("archived_at"):
        return "archived"
    return "open"


def inbox_url(upload_id: Any) -> Optional[str]:
    base = (settings.accutax_app_url or "").rstrip("/")
    return f"{base}/inbox?doc={int(upload_id)}" if base and upload_id is not None else None


def _date(v: Any) -> Optional[str]:
    if isinstance(v, dt.datetime):
        return v.isoformat()
    if isinstance(v, dt.date):
        return v.isoformat()
    return str(v) if v else None


def shape(row: Dict[str, Any], *, with_items: bool = False) -> Dict[str, Any]:
    """One inbox document as the tools and the bot see it."""
    meta = _json(row.get("metadata")) or {}
    meta = meta if isinstance(meta, dict) else {}
    meta.setdefault("channel", row.get("channel"))
    attachments = [a for a in (_json(row.get("attachments")) or []) if isinstance(a, dict)]
    files = []
    for a in attachments:
        f = {"attachment_id": a.get("id"), "filename": _text(a.get("filename"), 160), "doc_type": a.get("doc_type"),
             "read_by_ocr": a.get("ocr_status") == "done", "recorded_as": a.get("expense_id")}
        fields = fields_from_ocr(a.get("ocr_result")) if a.get("ocr_status") == "done" else None
        if fields:
            f["fields"] = fields
            if with_items:
                f["items"] = ocr_items(a.get("ocr_result"))
        files.append(f)
    via = meta.get("forwarded_via") if isinstance(meta.get("forwarded_via"), dict) else None
    einv = meta.get("einvoice") if isinstance(meta.get("einvoice"), dict) else None
    out = {
        "document_id": row.get("id"),
        "organization_id": row.get("organization_id"),
        "channel": (row.get("channel") or "EMAIL").lower(),
        "received_at": _date(row.get("received_at")),
        "sender_domain": sender_domain(row),
        "subject": _text(row.get("subject"), SUBJECT_CHARS),
        "kind": kind_of(meta, attachments),
        "state": state_of(row, meta, attachments),
        "recorded_as": row.get("expense_id") or next((a.get("expense_id") for a in attachments if a.get("expense_id")), None),
        "forwarded_by": via.get("provider") if via else None,
        "files": files,
        "url": inbox_url(row.get("id")),
    }
    if einv:
        totals = einv.get("totals") if isinstance(einv.get("totals"), dict) else {}
        out["einvoice"] = {"number": _text(einv.get("number"), 64), "date": _text(einv.get("issue_date"), 32),
                           "currency": _text(einv.get("currency"), 8), "subtotal": _num(totals.get("net")),
                           "vat": _num(totals.get("tax")), "total": _num(totals.get("payable"))}
    if meta.get("duplicate_of"):
        out["duplicate_of"] = [d.get("upload_id") for d in meta["duplicate_of"] if isinstance(d, dict)][:10]
    return out


def fetch(org_ids: Sequence[int], *, since: dt.datetime, document_ids: Optional[Sequence[int]] = None,
          limit: int = MAX_ROWS) -> Tuple[List[Dict[str, Any]], bool]:
    """Raw rows for these organizations received since `since`, newest first. Returns (rows, complete)."""
    if not org_ids:
        return [], True
    extra, tail = "", []
    if document_ids is not None:
        extra = "AND u.id = ANY(%s)"
        tail.append([int(d) for d in document_ids])
    tail.append(int(limit) + 1)
    try:
        conn = connection.get_connection()
    except Exception as e:  # noqa: BLE001
        raise InboxUnavailable(str(e)) from e
    try:
        with conn:
            with conn.cursor() as cur:
                cur.execute("SET LOCAL statement_timeout = '10s'")
                rows = []
                # email_uploads has row-level security: a row shows only once app.current_org names its company, so
                # each company is read on its own and the results merged, newest first.
                for oid in sorted({int(o) for o in org_ids}):
                    _scope(cur, oid)
                    cur.execute(_SQL.format(extra=extra), [[oid], since, *tail])
                    cols = [c[0] for c in cur.description]
                    rows.extend(dict(zip(cols, r)) for r in cur.fetchall())
                rows.sort(key=lambda r: (r.get("received_at") is not None, r.get("received_at"), r.get("id") or 0),
                          reverse=True)
    except Exception as e:  # noqa: BLE001 - a missing table on an older database, a timeout
        logger.warning("mail_inbox: reading email_uploads failed: %s", e)
        raise InboxUnavailable(str(e)) from e
    finally:
        conn.close()
    return rows[:limit], len(rows) <= limit


def recorded_numbers(pairs: Iterable[Tuple[int, str]]) -> Dict[Tuple[int, str], int]:
    """(organization id, normalized bill number) -> the id of a bill or expense already in the books with that number,
    for documents nobody linked to the bill they entered by hand."""
    pairs = {(int(o), n) for o, n in pairs if n}
    if not pairs:
        return {}
    orgs = sorted({o for o, _ in pairs})
    numbers = sorted({n for _, n in pairs})
    conn = connection.get_connection()
    try:
        with conn:
            with conn.cursor() as cur:
                cur.execute("SET LOCAL statement_timeout = '10s'")
                found = {}
                for oid in orgs:  # expense has row-level security too (see _scope)
                    _scope(cur, oid)
                    cur.execute(
                        "SELECT organization_id, lower(regexp_replace(receipt_number, '[^A-Za-z0-9]', '', 'g')) AS n, "
                        "MIN(id) FROM public.expense "
                        "WHERE organization_id = ANY(%s) AND voided_at IS NULL AND receipt_number IS NOT NULL "
                        "AND lower(regexp_replace(receipt_number, '[^A-Za-z0-9]', '', 'g')) = ANY(%s) "
                        "GROUP BY 1, 2",
                        ([oid], numbers),
                    )
                    found.update({(int(o), n): int(i) for o, n, i in cur.fetchall()})
    finally:
        conn.close()
    return {k: v for k, v in found.items() if k in pairs}


def numbers_of(doc: Dict[str, Any]) -> Set[str]:
    out = {normalize_number((f.get("fields") or {}).get("number")) for f in doc.get("files") or []}
    if doc.get("einvoice"):
        out.add(normalize_number(doc["einvoice"].get("number")))
    return {n for n in out if n}
