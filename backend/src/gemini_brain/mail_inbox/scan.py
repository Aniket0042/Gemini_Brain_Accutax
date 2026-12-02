"""
scan.py — The AP bot's inbox check: bills that reached the Accutax inbox some days ago and were never recorded
(mail connector plan, phase 1).

A document is flagged when it is a bill (not a statement, a duplicate or a Gmail confirmation), nobody created a bill
from it, rejected or archived it, it arrived at least `min_days` ago and within the lookback window, and no bill with
the same number is in the books (someone may have entered it by hand). Findings have the AP engine's item shape
(bots/open_docs_scan.due_items), so runs, the inbox and the monitor treat them like any AP finding.
"""
from __future__ import annotations

import datetime as dt
from typing import Any, Dict, List, Tuple

from gemini_brain.mail_inbox import documents

RULE = "received_not_recorded"
#: Days after which an open bill counts as overdue for this check, and as high severity.
HIGH_DAYS = 14


def item_key(org_id: int, document_id: Any) -> str:
    return f"inbox:{int(org_id)}:{document_id}"


def _days_ago(received: Any, now: dt.datetime) -> int:
    if isinstance(received, str):
        try:
            received = dt.datetime.fromisoformat(received)
        except ValueError:
            return 0
    if not isinstance(received, dt.datetime):
        return 0
    if received.tzinfo is None:
        received = received.replace(tzinfo=dt.timezone.utc)
    return max(0, (now - received).days)


def _money(amount: Any, currency: Any) -> str:
    return f"{currency or 'AED'} {float(amount):,.2f}" if amount is not None else ""


def not_recorded_items(org_id: int, *, min_days: int, lookback_days: int, now: dt.datetime | None = None
                       ) -> Tuple[List[Dict[str, Any]], int, bool]:
    """One finding per inbox bill left unrecorded. Returns (items, documents read, complete)."""
    now = now or dt.datetime.now(dt.timezone.utc)
    rows, complete = documents.fetch([org_id], since=now - dt.timedelta(days=lookback_days))
    docs = [documents.shape(r) for r in rows]
    candidates = [d for d in docs if d["kind"] == "bill" and d["state"] == "open"
                  and _days_ago(d["received_at"], now) >= min_days]
    pairs = [(org_id, n) for d in candidates for n in documents.numbers_of(d)]
    in_books = documents.recorded_numbers(pairs) if pairs else {}
    items: List[Dict[str, Any]] = []
    for d in candidates:
        if any((org_id, n) in in_books for n in documents.numbers_of(d)):
            continue
        fields = next((f["fields"] for f in d["files"] if f.get("fields")), None) or d.get("einvoice") or {}
        days = _days_ago(d["received_at"], now)
        currency = fields.get("currency")
        what = " ".join(p for p in (
            f"Bill {fields['number']}" if fields.get("number") else "A bill",
            f"from {fields['supplier']}" if fields.get("supplier") else
            (f"from {d['sender_domain']}" if d.get("sender_domain") else ""),
            f"for {_money(fields['total'], currency)}" if fields.get("total") is not None else "",
        ) if p)
        why = f"{what} arrived in the inbox {days} day{'s' if days != 1 else ''} ago and has not been recorded."
        items.append({
            "key": item_key(org_id, d["document_id"]), "rule": RULE, "organization_id": org_id,
            "currency": currency, "severity": "high" if days >= HIGH_DAYS else "medium", "why": why,
            "bill": {"document_id": None, "inbox_id": d["document_id"], "document_number": fields.get("number"),
                     "document_date": (fields.get("date") or (d["received_at"] or "")[:10]),
                     "vendor_name": fields.get("supplier") or d.get("sender_domain"),
                     "net_purchases": fields.get("subtotal"), "input_vat": fields.get("vat"),
                     "total": fields.get("total"), "days_waiting": days},
        })
    return items, len(docs), complete
