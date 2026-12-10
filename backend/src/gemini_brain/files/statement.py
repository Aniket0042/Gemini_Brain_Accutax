"""
statement.py — Reconcile a supplier statement with the supplier's bills in the books. Pure functions, no network.

`sheet_lines(content, filename)` reads the lines of an Excel or CSV statement in code. A PDF statement's lines come
from the chat file reader (`statement_lines`); `clean_lines` checks them either way. `reconcile(lines, booked, supplier)`
then gives three lists and the sums, all worked out here:

  matched                 a statement invoice and the booked bill it is (by number, else by amount and date)
  only_on_statement       invoices the supplier lists that are not in the books
  only_in_books           the supplier's booked bills, in the statement's period, that the statement does not list
  credits                 payments and credit notes on the statement (not compared: payments are not bills)

A statement line is an invoice when it has a debit (what the supplier charged) and a payment or credit when it has a
credit. A booked bill's amount is its net plus its input VAT (the statement shows the total).
"""
from __future__ import annotations

import csv
import datetime as dt
import io
import re
from typing import Any, Dict, List, Optional, Sequence

from gemini_brain.vat_review import duplicates

MONEY_TOLERANCE = 0.01
DATE_DAYS = 3
HEADER_SCAN_ROWS = 15
MAX_LINES = 2_000

_DATE = re.compile(r"^(date|doc(?:ument)?\.? date|invoice date|transaction date|posting date)$", re.I)
_REF = re.compile(r"^(ref(?:erence)?|invoice(?: no\.?| number| #)?|doc(?:ument)?(?: no\.?| number)?|number|no\.?|bill(?: no\.?)?)$", re.I)
_DESC = re.compile(r"^(description|details|narration|particulars|type|transaction)$", re.I)
_DEBIT = re.compile(r"^(debit|debits|invoice amount|charges|invoiced|dr)$", re.I)
_CREDIT = re.compile(r"^(credit|credits|payment|payments|paid|received|cr)$", re.I)
_BALANCE = re.compile(r"^(balance|running balance|closing balance)$", re.I)
_AMOUNT = re.compile(r"^(amount|total)$", re.I)


def _money(value: Any) -> Optional[float]:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return round(float(value), 2)
    text = str(value or "").strip()
    if not text or text in ("-", "—"):
        return None
    neg = text.startswith("(") and text.endswith(")")
    text = re.sub(r"[^\d.,\-]", "", text).replace(",", "")
    if not text or text in ("-", "."):
        return None
    try:
        number = float(text)
    except ValueError:
        return None
    return round(-abs(number) if neg else number, 2)


def _date(value: Any) -> Optional[str]:
    if isinstance(value, dt.datetime):
        return value.date().isoformat()
    if isinstance(value, dt.date):
        return value.isoformat()
    text = str(value or "").strip()
    if not text:
        return None
    try:
        return dt.date.fromisoformat(text[:10]).isoformat()
    except ValueError:
        pass
    m = re.match(r"^(\d{1,2})[/\-.](\d{1,2})[/\-.](\d{2,4})$", text)  # day first, as in the UAE
    if m:
        d, mo, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
        y += 2000 if y < 100 else 0
        try:
            return dt.date(y, mo, d).isoformat()
        except ValueError:
            return None
    return None


def _columns(row: Sequence[Any]) -> Dict[str, int]:
    found: Dict[str, int] = {}
    for i, cell in enumerate(row):
        head = str(cell or "").strip()
        for key, pattern in (("date", _DATE), ("reference", _REF), ("description", _DESC), ("debit", _DEBIT),
                             ("credit", _CREDIT), ("balance", _BALANCE), ("amount", _AMOUNT)):
            if key not in found and pattern.match(head):
                found[key] = i
                break
    return found


def _rows_of(content: bytes, filename: str) -> List[List[Any]]:
    if filename.lower().endswith(".csv"):
        text = content.decode("utf-8-sig", errors="replace")
        return [list(r) for r in csv.reader(io.StringIO(text))]
    from openpyxl import load_workbook

    book = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
    try:
        for sheet in book.worksheets:
            rows = [list(r) for r in sheet.iter_rows(values_only=True)]
            if any(any(c not in (None, "") for c in r) for r in rows):
                return rows
    finally:
        book.close()
    return []


def sheet_lines(content: bytes, filename: str) -> Dict[str, Any]:
    """The lines of an Excel or CSV statement: {"lines": [...], "closing_balance": x}; or {"note": why} when the
    layout is not recognised (a header row with a date and a debit, credit or amount column is needed)."""
    try:
        rows = _rows_of(content, filename)
    except Exception:  # noqa: BLE001 - a damaged file
        return {"lines": [], "note": "The spreadsheet could not be opened."}
    header, cols = None, {}
    for n, row in enumerate(rows[:HEADER_SCAN_ROWS]):
        got = _columns(row)
        if "date" in got and ({"debit", "credit", "amount"} & set(got)):
            header, cols = n, got
            break
    if header is None:
        return {"lines": [], "note": ("The statement layout is not recognised: it needs a header row with Date and "
                                      "Debit, Credit or Amount columns. Ask the person for a PDF or fix the headers.")}
    lines: List[Dict[str, Any]] = []
    for row in rows[header + 1:header + 1 + MAX_LINES]:
        cell = lambda k: row[cols[k]] if k in cols and cols[k] < len(row) else None  # noqa: E731
        day = _date(cell("date"))
        debit, credit = _money(cell("debit")), _money(cell("credit"))
        if "amount" in cols and debit is None and credit is None:
            amount = _money(cell("amount"))
            debit, credit = (amount, None) if amount is not None and amount >= 0 else (None, abs(amount) if amount else None)
        if day is None or (debit is None and credit is None):
            continue  # a blank, a total or a note row
        lines.append({"date": day, "reference": str(cell("reference") or "").strip() or None,
                      "description": str(cell("description") or "").strip() or None,
                      "debit": debit, "credit": credit, "balance": _money(cell("balance"))})
    closing = next((l["balance"] for l in reversed(lines) if l["balance"] is not None), None)
    return {"lines": lines, "closing_balance": closing}


def clean_lines(raw: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Statement lines in one shape. Lines with no amount or no usable date are dropped (and counted by the caller)."""
    out = []
    for r in raw or []:
        debit, credit = _money(r.get("debit")), _money(r.get("credit"))
        if debit is None and credit is None:
            continue
        out.append({"date": _date(r.get("date")), "reference": (str(r.get("reference") or "").strip() or None),
                    "description": (str(r.get("description") or "").strip() or None),
                    "debit": debit, "credit": credit, "balance": _money(r.get("balance"))})
    return out


def _gross(bill: Dict[str, Any]) -> Optional[float]:
    net = bill.get("net_purchases")
    if not isinstance(net, (int, float)):
        return None
    vat = bill.get("input_vat")
    return round(float(net) + (float(vat) if isinstance(vat, (int, float)) else 0.0), 2)


def _day(value: Any) -> Optional[dt.date]:
    try:
        return dt.date.fromisoformat(str(value or "")[:10])
    except ValueError:
        return None


def _supplier_bills(booked: Sequence[Dict[str, Any]], supplier: str) -> List[Dict[str, Any]]:
    want = duplicates.vendor_key(supplier)
    usable, _ = duplicates.usable(booked)
    return [b for b in usable if want and (duplicates.vendor_key(b.get("vendor_name")) == want
                                           or duplicates._similar(want, duplicates.vendor_key(b.get("vendor_name"))))]


def _book(b: Dict[str, Any]) -> Dict[str, Any]:
    return {"number": b.get("document_number"), "date": b.get("document_date"), "total": _gross(b),
            "net": b.get("net_purchases"), "vat": b.get("input_vat"), "status": b.get("status"),
            "document_id": b.get("document_id")}


def reconcile(lines: Sequence[Dict[str, Any]], booked: Sequence[Dict[str, Any]], supplier: str) -> Dict[str, Any]:
    """Match the statement's invoices with the supplier's booked bills. `lines` come from clean_lines."""
    bills = _supplier_bills(booked, supplier)
    free = list(bills)
    matched: List[Dict[str, Any]] = []
    only_statement: List[Dict[str, Any]] = []
    credits: List[Dict[str, Any]] = []
    for line in lines:
        if not (line.get("debit") or 0) > 0:
            credits.append(line)
            continue
        amount, day = line["debit"], _day(line.get("date"))
        ref = duplicates.number_key(line.get("reference"))
        hit, how = None, None
        for b in free:
            if ref and duplicates.number_key(b.get("document_number")) == ref:
                hit, how = b, "number"
                break
        if hit is None:
            for b in free:
                bday, gross = _day(b.get("document_date")), _gross(b)
                if gross is not None and abs(gross - amount) <= MONEY_TOLERANCE and (
                        day is None or bday is None or abs((bday - day).days) <= DATE_DAYS):
                    hit, how = b, "amount"
                    break
        if hit is None:
            only_statement.append(line)
            continue
        free.remove(hit)
        gross = _gross(hit)
        row = {"statement": line, "book": _book(hit), "matched_by": how, "reasons": []}
        if gross is not None and abs(gross - amount) > MONEY_TOLERANCE:
            row["reasons"].append(f"amount differs: statement {amount:,.2f}, books {gross:,.2f}")
        if how == "amount":
            row["reasons"].append(f"bill number differs: statement {line.get('reference')}, books {hit.get('document_number')}")
        matched.append(row)
    days = [d for d in (_day(l.get("date")) for l in lines) if d]
    only_books = [b for b in free if not days or (_day(b.get("document_date")) is not None
                                                   and min(days) - dt.timedelta(days=DATE_DAYS) <= _day(b.get("document_date"))
                                                   <= max(days) + dt.timedelta(days=DATE_DAYS))]
    off = [m for m in matched if m["reasons"]]
    stmt_only = round(sum(l["debit"] for l in only_statement), 2)
    books_only = round(sum(_gross(b) or 0.0 for b in only_books), 2)
    return {
        "matched": matched, "only_on_statement": only_statement, "only_in_books": [_book(b) for b in only_books],
        "credits": credits,
        "totals": {"invoices_on_statement": sum(1 for l in lines if (l.get("debit") or 0) > 0),
                   "matched": len(matched), "matched_with_differences": len(off),
                   "only_on_statement": len(only_statement), "only_on_statement_total": stmt_only,
                   "only_in_books": len(only_books), "only_in_books_total": books_only,
                   "invoice_gap": round(stmt_only - books_only, 2),
                   "credits_count": len(credits), "credits_total": round(sum(l.get("credit") or 0 for l in credits), 2)},
        "books_bills_for_supplier": len(bills),
    }


def period(lines: Sequence[Dict[str, Any]], today: dt.date) -> tuple:
    """The dates to load the supplier's bills for: the statement's lines plus a margin; a year back with no dates."""
    days = [d for d in (_day(l.get("date")) for l in lines) if d]
    if not days:
        return today - dt.timedelta(days=365), today
    return min(days) - dt.timedelta(days=30), min(max(days) + dt.timedelta(days=30), today)
