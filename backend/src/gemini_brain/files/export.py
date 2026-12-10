"""
export.py — The rows of a file-action result, shaped as a table a report, PDF or Excel can be built from.

files_check_bills and files_reconcile_statement answer with nested lists. A person who then says "make a PDF of that"
should get exactly that result, not a report of whatever the books query returned alongside it (agent/preview.export_rows
uses these rows first). Every value is copied from the tool result, never recomputed.
"""
from __future__ import annotations

from typing import Any, Dict, List

TOOLS = frozenset({"files_check_bills", "files_reconcile_statement"})

_VERDICTS = {"booked": "Booked", "different": "Booked, different", "not_booked": "Not booked",
             "duplicate_in_folder": "Duplicate in folder", "duplicate_in_books": "Duplicate in books",
             "not_a_bill": "Not a bill", "not_read": "Not read"}


def _check_rows(result: Dict[str, Any]) -> List[Dict[str, Any]]:
    return [{"File": r.get("file"), "Supplier": r.get("supplier") or "", "Bill no.": r.get("number") or "",
             "Date": r.get("date") or "", "Total": r.get("total"),
             "Result": _VERDICTS.get(r.get("verdict"), r.get("verdict")),
             "Why": "; ".join(r.get("reasons") or [])} for r in result.get("rows") or []]


def _statement_rows(result: Dict[str, Any]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for m in result.get("matched") or []:
        s, b = m.get("statement") or {}, m.get("book") or {}
        out.append({"Result": "Matched" if not m.get("reasons") else "Matched, differs", "Reference": s.get("reference") or b.get("number") or "",
                    "Date": s.get("date") or b.get("date") or "", "Statement amount": s.get("debit"),
                    "Books amount": b.get("total") if b.get("total") is not None else b.get("gross"),
                    "Note": "; ".join(m.get("reasons") or [])})
    for s in result.get("only_on_statement") or []:
        out.append({"Result": "Only on statement", "Reference": s.get("reference") or "", "Date": s.get("date") or "",
                    "Statement amount": s.get("debit"), "Books amount": None, "Note": ""})
    for b in result.get("only_in_books") or []:
        out.append({"Result": "Only in books", "Reference": b.get("number") or b.get("document_number") or "",
                    "Date": b.get("date") or b.get("document_date") or "", "Statement amount": None,
                    "Books amount": b.get("total") if b.get("total") is not None else b.get("gross"), "Note": ""})
    for c in result.get("credits") or []:
        out.append({"Result": "Payment or credit", "Reference": c.get("reference") or "", "Date": c.get("date") or "",
                    "Statement amount": c.get("credit"), "Books amount": None, "Note": ""})
    return out


def rows_of(tool: str, result: Dict[str, Any]) -> List[Dict[str, Any]]:
    """The table of one file-action result; [] for any other tool or an error result."""
    if tool not in TOOLS or not isinstance(result, dict) or result.get("error"):
        return []
    return _check_rows(result) if tool == "files_check_bills" else _statement_rows(result)
