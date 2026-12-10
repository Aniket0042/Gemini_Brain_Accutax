"""files/statement.py and files_reconcile_statement: no network, no model."""
from __future__ import annotations

import datetime as dt
import io
import time
from unittest.mock import patch

import pytest
from openpyxl import Workbook

from gemini_brain.agent import tools as agent_tools
from gemini_brain.files import actions_tool, reading, statement
from gemini_brain.semantic.catalog import ToolInputError
from gemini_brain.vat_review.scan import Scan


def book(number, net, vat, date, vendor="Desert Line Transport LLC", status="posted"):
    return {"document_number": number, "document_id": f"id-{number}", "vendor_name": vendor, "net_purchases": net,
            "input_vat": vat, "document_date": date, "status": status}


def line(date, ref, debit=None, credit=None, balance=None, description=None):
    return {"date": date, "reference": ref, "description": description, "debit": debit, "credit": credit, "balance": balance}


def xlsx(rows):
    wb = Workbook()
    ws = wb.active
    for r in rows:
        ws.append(r)
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def test_an_excel_statement_is_read_into_lines_with_a_closing_balance():
    content = xlsx([["Desert Line Transport LLC"], ["Statement of account"], [],
                    ["Date", "Invoice No", "Description", "Debit", "Credit", "Balance"],
                    [dt.date(2026, 10, 3), "DL-101", "Freight", 2100.0, None, 2100.0],
                    ["12/10/2026", "DL-102", "Freight", "1,050.00", None, "3,150.00"],
                    [dt.date(2026, 10, 20), "PAY-1", "Payment received", None, 2100.0, 1050.0],
                    ["Total", None, None, 3150.0, 2100.0, 1050.0]])
    out = statement.sheet_lines(content, "stmt.xlsx")
    assert [l["reference"] for l in out["lines"]] == ["DL-101", "DL-102", "PAY-1"]
    assert out["lines"][1]["date"] == "2026-10-12" and out["lines"][1]["debit"] == 1050.0
    assert out["lines"][2]["credit"] == 2100.0 and out["closing_balance"] == 1050.0


def test_a_csv_with_one_signed_amount_column_splits_into_debits_and_credits():
    out = statement.sheet_lines(b"Date,Reference,Amount\n2026-10-03,A1,500.00\n2026-10-09,PAY,-500.00\n", "s.csv")
    assert out["lines"][0]["debit"] == 500.0 and out["lines"][1]["credit"] == 500.0


def test_a_layout_it_cannot_read_says_so_instead_of_guessing():
    out = statement.sheet_lines(xlsx([["foo", "bar"], [1, 2]]), "x.xlsx")
    assert out["lines"] == [] and "not recognised" in out["note"]


def test_matching_by_number_amount_and_the_three_lists():
    lines = [line("2026-10-03", "DL-101", debit=2100.0), line("2026-10-12", "DL-102", debit=1050.0),
             line("2026-10-15", "DL-103", debit=525.0), line("2026-10-20", "PAY-1", credit=2100.0)]
    books = [book("DL-101", 2000.0, 100.0, "2026-10-03"),                  # matches: 2,100.00
             book("DL-102", 900.0, 45.0, "2026-10-12"),                    # number matches, amount differs
             book("DL-200", 400.0, 20.0, "2026-10-18"),                    # only in books
             book("X-1", 100.0, 5.0, "2026-10-05", vendor="Someone Else")]  # another supplier: ignored
    r = statement.reconcile(lines, books, "Desert Line Transport")
    assert [m["statement"]["reference"] for m in r["matched"]] == ["DL-101", "DL-102"]
    assert r["matched"][0]["reasons"] == []
    assert "amount differs: statement 1,050.00, books 945.00" in r["matched"][1]["reasons"][0]
    assert [l["reference"] for l in r["only_on_statement"]] == ["DL-103"]
    assert [b["number"] for b in r["only_in_books"]] == ["DL-200"]
    assert [l["reference"] for l in r["credits"]] == ["PAY-1"]
    t = r["totals"]
    assert (t["only_on_statement_total"], t["only_in_books_total"], t["invoice_gap"]) == (525.0, 420.0, 105.0)
    assert t["credits_total"] == 2100.0 and t["matched_with_differences"] == 1


def test_a_bill_booked_under_another_number_is_matched_by_amount_and_date_and_used_once():
    lines = [line("2026-10-03", "DL-101", debit=2100.0), line("2026-10-04", "DL-102", debit=2100.0)]
    r = statement.reconcile(lines, [book("MANUAL-7", 2000.0, 100.0, "2026-10-03")], "Desert Line Transport LLC")
    assert len(r["matched"]) == 1 and r["matched"][0]["matched_by"] == "amount"
    assert "bill number differs" in r["matched"][0]["reasons"][0]
    assert len(r["only_on_statement"]) == 1  # the one booked bill is not reused for the second line


def test_voided_bills_and_bills_outside_the_period_are_left_out():
    lines = [line("2026-10-03", "DL-101", debit=2100.0)]
    books = [book("DL-101", 2000.0, 100.0, "2026-10-03", status="voided"),
             book("OLD", 10.0, 0.5, "2026-01-01")]
    r = statement.reconcile(lines, books, "Desert Line Transport")
    assert r["matched"] == [] and r["only_in_books"] == [] and len(r["only_on_statement"]) == 1


def test_clean_lines_drops_rows_with_no_amount():
    out = statement.clean_lines([{"date": "03/10/2026", "reference": " A1 ", "debit": "100"}, {"date": "x"}])
    assert len(out) == 1 and out[0]["date"] == "2026-10-03" and out[0]["debit"] == 100.0


def test_period_adds_a_margin_and_never_passes_today():
    today = dt.date(2026, 12, 10)
    start, end = statement.period([line("2026-10-03", "a", debit=1.0), line("2026-12-05", "b", debit=1.0)], today)
    assert start == dt.date(2026, 9, 3) and end == today


# ---- the tool -------------------------------------------------------------------------------------------------------

def ctx():
    return agent_tools.ToolContext(organization_ids=[7], subject="u", deadline=time.monotonic() + 60, user_id=5,
                                   session_id="s1")


@pytest.fixture
def drive():
    class Ids:
        def resolve(self, uid, short):
            return {"id": short, "name": "Statement"}
    client = type("C", (), {})()
    with patch.object(actions_tool, "_stores_for", return_value=["gdrive"]), \
            patch.object(actions_tool, "_module", return_value=(None, client, type("S", (), {"ids": Ids()})())):
        yield client


def test_an_excel_statement_is_reconciled_with_the_given_supplier(drive):
    content = xlsx([["Date", "Reference", "Debit", "Credit"], ["2026-10-03", "DL-101", 2100.0, None]])
    drive.download = lambda uid, ref: (content, "stmt.xlsx")
    scan = Scan(bills=[book("DL-101", 2000.0, 100.0, "2026-10-03")], complete=True)
    with patch.object(actions_tool, "scan_bills", return_value=scan):
        out = actions_tool.reconcile_statement({"store": "gdrive", "file_id": "gd_1", "supplier": "Desert Line Transport"}, ctx())
    assert out["totals"]["matched"] == 1 and out["matched"]["count"] == 1 and "warning" not in out


def test_an_excel_statement_without_a_supplier_asks_for_one(drive):
    drive.download = lambda uid, ref: (xlsx([["Date", "Debit"], ["2026-10-03", 5.0]]), "s.xlsx")
    with pytest.raises(ToolInputError, match="supplier"):
        actions_tool.reconcile_statement({"store": "gdrive", "file_id": "gd_1"}, ctx())


def test_a_pdf_statement_uses_the_reader_and_its_own_supplier_name(drive):
    drive.download = lambda uid, ref: (b"%PDF", "stmt.pdf")
    read = {"read": True, "fields": {"document_type": "statement", "vendor_name": "Desert Line Transport LLC",
                                     "closing_balance": 1050.0},
            "statement_lines": [line("2026-10-03", "DL-101", debit=2100.0)]}
    with patch.object(actions_tool.gmail_tool, "read_file_bytes", return_value=read), \
            patch.object(actions_tool, "scan_bills", return_value=Scan(bills=[], complete=False, why_incomplete="time ran out")):
        out = actions_tool.reconcile_statement({"store": "gdrive", "file_id": "gd_1"}, ctx())
    assert out["supplier"] == "Desert Line Transport LLC" and out["statement_closing_balance"] == 1050.0
    assert out["totals"]["only_on_statement"] == 1
    assert "No bills of this supplier" in out["warning"] and "time ran out" in out["books_incomplete"]


def test_a_file_that_is_not_a_statement_or_cannot_be_read_is_refused_plainly(drive):
    drive.download = lambda uid, ref: (b"%PDF", "inv.pdf")
    with patch.object(actions_tool.gmail_tool, "read_file_bytes",
                      return_value={"read": True, "fields": {"document_type": "tax_invoice"}}):
        assert "not a statement" in actions_tool.reconcile_statement({"store": "gdrive", "file_id": "gd_1"}, ctx())["error"]
    with patch.object(actions_tool.gmail_tool, "read_file_bytes", return_value={"read": False, "note": "Scan too poor."}):
        assert actions_tool.reconcile_statement({"store": "gdrive", "file_id": "gd_1"}, ctx())["error"] == "Scan too poor."

    def boom(uid, ref):
        raise reading.NotReadable("This is a folder, not a file.")
    drive.download = boom
    assert "folder" in actions_tool.reconcile_statement({"store": "gdrive", "file_id": "gd_1"}, ctx())["error"]


def test_long_lists_are_capped_but_the_totals_cover_every_row():
    capped = actions_tool._capped(list(range(100)))
    assert len(capped["rows"]) == actions_tool.LIST_CAP and capped["count"] == 100 and capped["shown"] == actions_tool.LIST_CAP
