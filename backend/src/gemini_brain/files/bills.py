"""
bills.py — Compare bills read from a folder with the bills in the books. Pure functions, no I/O.

`judge(read_files, booked)` gives one row per file with a verdict, worked out here and never by the model:

  booked               a bill with the same supplier and number is in the books, and the figures agree
  different            it is in the books, but the net, VAT or date differs (the reasons say how)
  not_booked           nothing in the books matches
  duplicate_in_folder  the same supplier and number appear in an earlier file of this folder
  duplicate_in_books   more than one booked bill matches (it was entered twice)
  not_a_bill           the file is a statement, contract or other document
  not_read             the file could not be read (the note says why)

Each row also lists `missing` details a bill should carry (supplier tax number, bill number, VAT amount).
Figures come from the reader (`fields`) and from the books (`scan_bills` rows: vendor_name, document_number,
document_date, net_purchases, input_vat, currency, status).
"""
from __future__ import annotations

import datetime as dt
from typing import Any, Dict, List, Optional, Sequence

from gemini_brain.vat_review import duplicates

MONEY_TOLERANCE = 0.01
DATE_DAYS = 3

VERDICTS = ("booked", "different", "not_booked", "duplicate_in_folder", "duplicate_in_books", "not_a_bill", "not_read")


def _day(value: Any) -> Optional[dt.date]:
    try:
        return dt.date.fromisoformat(str(value or "")[:10])
    except ValueError:
        return None


def _num(value: Any) -> Optional[float]:
    return round(float(value), 2) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def file_net(fields: Dict[str, Any]) -> Optional[float]:
    """The bill's net amount: the printed subtotal, else the total less the VAT when both are known."""
    net = _num(fields.get("subtotal"))
    if net is not None:
        return net
    total, tax = _num(fields.get("grand_total")), _num(fields.get("tax_total"))
    return round(total - tax, 2) if total is not None and tax is not None else None


def missing_details(fields: Dict[str, Any]) -> List[str]:
    out = []
    if not str(fields.get("vendor_name") or "").strip():
        out.append("supplier name")
    if not str(fields.get("vendor_tax_id") or "").strip():
        out.append("supplier tax number")
    if not str(fields.get("document_number") or "").strip():
        out.append("bill number")
    if not str(fields.get("date") or "").strip():
        out.append("bill date")
    if _num(fields.get("tax_total")) is None:
        out.append("VAT amount")
    return out


def _same_vendor(a: str, b: str) -> bool:
    return bool(a) and bool(b) and (a == b or duplicates._similar(a, b))


def _books_matches(fields: Dict[str, Any], booked: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    """The booked bills that are this bill: by supplier and number, else by supplier, amount and date."""
    vendor = duplicates.vendor_key(fields.get("vendor_name"))
    number = duplicates.number_key(fields.get("document_number"))
    by_number = [b for b in booked if number and duplicates.number_key(b.get("document_number")) == number]
    same = [b for b in by_number if _same_vendor(vendor, duplicates.vendor_key(b.get("vendor_name")))]
    if same:
        return {"bills": same, "how": "number"}
    net, day = file_net(fields), _day(fields.get("date"))
    if vendor and net is not None and day is not None:
        near = []
        for b in booked:
            bday, bnet = _day(b.get("document_date")), _num(b.get("net_purchases"))
            if (bday is not None and bnet is not None and abs(abs(bnet) - abs(net)) <= MONEY_TOLERANCE
                    and abs((bday - day).days) <= DATE_DAYS
                    and _same_vendor(vendor, duplicates.vendor_key(b.get("vendor_name")))):
                near.append(b)
        if near:
            return {"bills": near, "how": "amount"}
    return {"bills": [], "how": None, "other_supplier": [b for b in by_number][:1]}


def _differences(fields: Dict[str, Any], bill: Dict[str, Any]) -> List[str]:
    """How the file differs from the booked bill. Empty means the figures agree."""
    out: List[str] = []
    cur_file, cur_books = fields.get("currency"), bill.get("currency")
    if cur_file and cur_books and cur_file != cur_books:
        return [f"currency differs (file {cur_file}, books {cur_books}); amounts not compared"]
    net, bnet = file_net(fields), _num(bill.get("net_purchases"))
    if net is not None and bnet is not None and abs(abs(net) - abs(bnet)) > MONEY_TOLERANCE:
        out.append(f"net differs: file {net:,.2f}, books {bnet:,.2f}")
    tax, btax = _num(fields.get("tax_total")), _num(bill.get("input_vat"))
    if tax is not None and btax is not None and abs(abs(tax) - abs(btax)) > MONEY_TOLERANCE:
        out.append(f"VAT differs: file {tax:,.2f}, books {btax:,.2f}")
    day, bday = _day(fields.get("date")), _day(bill.get("document_date"))
    if day is not None and bday is not None and abs((day - bday).days) > DATE_DAYS:
        out.append(f"date differs: file {day.isoformat()}, books {bday.isoformat()}")
    if duplicates.number_key(fields.get("document_number")) != duplicates.number_key(bill.get("document_number")):
        out.append(f"bill number differs: file {fields.get('document_number')}, books {bill.get('document_number')}")
    return out


def _row(entry: Dict[str, Any], verdict: str, reasons: Sequence[str] = (), **extra: Any) -> Dict[str, Any]:
    fields = entry.get("fields") or {}
    return {"file": entry.get("filename"), "file_id": entry.get("file_id"), "verdict": verdict,
            "supplier": fields.get("vendor_name"), "number": fields.get("document_number"), "date": fields.get("date"),
            "currency": fields.get("currency"), "net": file_net(fields), "vat": _num(fields.get("tax_total")),
            "total": _num(fields.get("grand_total")), "reasons": list(reasons),
            "missing": missing_details(fields) if verdict not in ("not_read", "not_a_bill") else [], **extra}


def judge(files: Sequence[Dict[str, Any]], booked: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """One row per file, in the order given. `booked` are the usable bills of ONE organization."""
    from gemini_brain.uploads.extract import BILL_TYPES

    books, _ = duplicates.usable(booked)
    seen: Dict[tuple, str] = {}
    rows: List[Dict[str, Any]] = []
    for entry in files:
        fields = entry.get("fields") or {}
        if not entry.get("read"):
            rows.append(_row(entry, "not_read", [entry.get("note") or "The file could not be read."]))
            continue
        if fields.get("document_type") not in BILL_TYPES:
            kind = str(fields.get("document_type") or "other").replace("_", " ")
            rows.append(_row(entry, "not_a_bill", [f"This is a {kind}, not a bill."]))
            continue
        vendor, number = duplicates.vendor_key(fields.get("vendor_name")), duplicates.number_key(fields.get("document_number"))
        key = (vendor, number) if vendor and number else (vendor, file_net(fields), str(fields.get("date") or ""))
        if all(key) and key in seen:
            rows.append(_row(entry, "duplicate_in_folder", [f"Same supplier and number as {seen[key]}."]))
            continue
        if all(key):
            seen[key] = str(entry.get("filename") or "an earlier file")
        found = _books_matches(fields, books)
        bills = found["bills"]
        if not bills:
            other = found.get("other_supplier") or []
            why = ["No bill with this supplier and number, or with this amount and date, is in the books."]
            if other:
                why.append(f"A bill with number {other[0].get('document_number')} exists under "
                           f"{other[0].get('vendor_name')}, a different supplier.")
            rows.append(_row(entry, "not_booked", why))
            continue
        if len(bills) > 1:
            rows.append(_row(entry, "duplicate_in_books",
                             [f"{len(bills)} bills in the books match this one (entered more than once)."],
                             books=[_booked(b) for b in bills]))
            continue
        diffs = _differences(fields, bills[0])
        # Matched by amount and date while the numbers differ: say so, it is likely the same bill under another number.
        if found["how"] == "amount" and not diffs:
            diffs = ["Matched by supplier, amount and date only."]
        verdict = "different" if any("differs" in d and not d.startswith("currency") for d in diffs) else "booked"
        rows.append(_row(entry, verdict, diffs, books=[_booked(bills[0])]))
    return rows


def _booked(b: Dict[str, Any]) -> Dict[str, Any]:
    return {"supplier": b.get("vendor_name"), "number": b.get("document_number"), "date": b.get("document_date"),
            "net": _num(b.get("net_purchases")), "vat": _num(b.get("input_vat")), "status": b.get("status"),
            "document_id": b.get("document_id")}


def summarize(rows: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    """Counts per verdict, and the amount not in the books per currency, all added in code."""
    counts = {v: 0 for v in VERDICTS}
    unbooked: Dict[str, float] = {}
    for r in rows:
        counts[r["verdict"]] += 1
        if r["verdict"] == "not_booked" and r.get("total") is not None:
            cur = r.get("currency") or ""
            unbooked[cur] = round(unbooked.get(cur, 0.0) + r["total"], 2)
    return {"files": len(rows), "by_verdict": {k: v for k, v in counts.items() if v},
            "not_booked_total": [{"currency": c, "amount": a} for c, a in unbooked.items()],
            "with_missing_details": sum(1 for r in rows if r["missing"])}


def books_range(files: Sequence[Dict[str, Any]], today: dt.date, margin_days: int = 60) -> tuple:
    """The dates to load booked bills for: the read files' dates plus a margin; a year back when a bill has no date."""
    from gemini_brain.uploads.extract import BILL_TYPES

    dates = [_day((f.get("fields") or {}).get("date")) for f in files
             if f.get("read") and (f.get("fields") or {}).get("document_type") in BILL_TYPES]
    days = [d for d in dates if d]
    if not days or len(days) < len(dates):
        days += [today - dt.timedelta(days=365), today]
    return min(days) - dt.timedelta(days=margin_days), min(max(days) + dt.timedelta(days=margin_days), today)
