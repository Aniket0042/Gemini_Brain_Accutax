"""files/bills.py (verdicts) and files/actions_tool.py (files_check_bills): no network, no model."""
from __future__ import annotations

import datetime as dt
import time
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from gemini_brain.agent import tools as agent_tools
from gemini_brain.files import actions_tool, bills
from gemini_brain.semantic.catalog import ToolInputError
from gemini_brain.vat_review.scan import Scan


def read(name, number, vendor="Falcon Office Supplies LLC", net=3500.0, vat=175.0, date="2026-11-18", trn="100200300400003",
         doc_type="tax_invoice", currency="AED", fid=None):
    fields = {"document_type": doc_type, "vendor_name": vendor, "vendor_tax_id": trn, "document_number": number,
              "date": date, "currency": currency, "subtotal": net, "tax_total": vat,
              "grand_total": None if net is None else round(net + (vat or 0), 2)}
    return {"read": True, "filename": name, "file_id": fid or f"gd_{name}", "fields": fields}


def booked(number, vendor="Falcon Office Supplies", net=3500.0, vat=175.0, date="2026-11-18", status="posted"):
    return {"document_number": number, "document_id": f"id-{number}", "vendor_name": vendor, "net_purchases": net,
            "input_vat": vat, "document_date": date, "status": status, "currency": "AED"}


def verdicts(files, books):
    return [r["verdict"] for r in bills.judge(files, books)]


def test_a_bill_in_the_books_with_the_same_figures_is_booked():
    rows = bills.judge([read("a.pdf", "FOS-1187")], [booked("FOS-1187")])
    assert rows[0]["verdict"] == "booked" and rows[0]["reasons"] == [] and rows[0]["missing"] == []


def test_number_spelling_and_supplier_suffix_do_not_hide_a_match():
    assert verdicts([read("a.pdf", "fos-01187", vendor="Falcon Office Supplies L.L.C")], [booked("FOS-1187")]) == ["booked"]
    assert verdicts([read("a.pdf", "inv-0012")], [booked("INV12")]) == ["booked"]


def test_a_different_net_vat_or_date_is_reported_with_both_figures():
    rows = bills.judge([read("a.pdf", "N1", net=4000.0, vat=200.0, date="2026-11-25")], [booked("N1")])
    assert rows[0]["verdict"] == "different"
    text = " | ".join(rows[0]["reasons"])
    assert "net differs: file 4,000.00, books 3,500.00" in text
    assert "VAT differs: file 200.00, books 175.00" in text
    assert "date differs" in text


def test_nothing_in_the_books_is_not_booked_and_the_total_is_added_in_code():
    files = [read("a.pdf", "X1", net=100.0, vat=5.0), read("b.pdf", "X2", net=200.0, vat=10.0, vendor="Nimbus Cloud FZ-LLC")]
    rows = bills.judge(files, [booked("OTHER")])
    assert [r["verdict"] for r in rows] == ["not_booked", "not_booked"]
    assert bills.summarize(rows)["not_booked_total"] == [{"currency": "AED", "amount": 315.0}]


def test_the_same_number_under_another_supplier_is_not_a_match_but_is_mentioned():
    rows = bills.judge([read("a.pdf", "INV-7", vendor="Nimbus Cloud")], [booked("INV-7", vendor="Desert Line")])
    assert rows[0]["verdict"] == "not_booked"
    assert "different supplier" in " ".join(rows[0]["reasons"])


def test_amount_and_date_match_a_bill_booked_under_another_number():
    rows = bills.judge([read("a.pdf", "FOS-9")], [booked("MANUAL-1")])
    assert rows[0]["verdict"] == "different"
    assert any("bill number differs" in r for r in rows[0]["reasons"])


def test_the_same_bill_twice_in_a_folder_and_twice_in_the_books():
    files = [read("a.pdf", "D1", fid="gd_a"), read("a copy.pdf", "D1", fid="gd_b")]
    rows = bills.judge(files, [booked("D1")])
    assert [r["verdict"] for r in rows] == ["booked", "duplicate_in_folder"]
    assert "a.pdf" in rows[1]["reasons"][0]
    twice = bills.judge([read("a.pdf", "D1")], [booked("D1"), booked("D1")])
    assert twice[0]["verdict"] == "duplicate_in_books"


def test_statements_and_unread_files_are_not_judged_as_bills():
    rows = bills.judge([read("s.pdf", None, doc_type="statement"),
                        {"read": False, "filename": "bad.pdf", "file_id": "gd_x", "note": "Scan too poor."}], [])
    assert [r["verdict"] for r in rows] == ["not_a_bill", "not_read"]
    assert rows[1]["reasons"] == ["Scan too poor."]


def test_missing_details_are_listed_per_file():
    rows = bills.judge([read("a.pdf", "N9", trn=None, vat=None)], [])
    assert rows[0]["missing"] == ["supplier tax number", "VAT amount"]
    assert bills.summarize(rows)["with_missing_details"] == 1


def test_voided_books_bills_are_ignored():
    assert verdicts([read("a.pdf", "V1")], [booked("V1", status="voided")]) == ["not_booked"]


def test_a_foreign_currency_bill_is_matched_but_amounts_are_not_compared():
    rows = bills.judge([read("a.pdf", "U1", currency="USD", net=950.0, vat=0.0)], [booked("U1", net=3500.0)])
    assert rows[0]["verdict"] == "booked" and "currency differs" in rows[0]["reasons"][0]


def test_books_range_covers_the_files_and_falls_back_to_a_year_for_undated_bills():
    today = dt.date(2026, 12, 10)
    start, end = bills.books_range([read("a.pdf", "1", date="2026-11-18")], today)
    assert start == dt.date(2026, 9, 19) and end == today
    start, _ = bills.books_range([read("a.pdf", "1", date=None)], today)
    assert start <= today - dt.timedelta(days=365)


# ---- the tool ------------------------------------------------------------------------------------------------------

def ctx(orgs=(7,)):
    return agent_tools.ToolContext(organization_ids=list(orgs), subject="u", deadline=time.monotonic() + 60,
                                   user_id=5, session_id="s1")


@pytest.fixture
def connected():
    with patch.object(actions_tool, "_stores_for", return_value=["gdrive"]):
        yield


def test_the_tool_is_offered_only_when_a_store_is_connected():
    with patch.object(actions_tool, "_stores_for", return_value=[]):
        assert not actions_tool.offered(ctx()) and actions_tool.specs(ctx()) == []
    with patch.object(actions_tool, "_stores_for", return_value=["sharepoint", "gdrive"]):
        spec = actions_tool.specs(ctx())[0]["toolSpec"]
        assert actions_tool.offered(ctx())
        assert spec["inputSchema"]["json"]["properties"]["store"]["enum"] == ["sharepoint", "gdrive"]
        assert "ReadWrite" not in spec["description"]


def test_checking_a_folder_reads_the_files_compares_with_the_books_and_summarises(connected):
    listed = [{"file_id": "gd_a", "name": "a.pdf", "kind": "pdf"}, {"file_id": "gd_b", "name": "b.pdf", "kind": "pdf"}]
    entries = [read("a.pdf", "FOS-1187", fid="gd_a"), read("b.pdf", "NEW-1", net=100.0, vat=5.0, fid="gd_b")]
    scan = Scan(bills=[booked("FOS-1187")], complete=True)
    with patch.object(actions_tool, "_folder_files", return_value=(listed, "Bills", False)), \
            patch.object(actions_tool, "_read_all", return_value=(entries, [])), \
            patch.object(actions_tool, "scan_bills", return_value=scan) as scanned:
        out = actions_tool.check_bills({"store": "gdrive", "folder_id": "gd_folder"}, ctx())
    assert [r["verdict"] for r in out["rows"]] == ["booked", "not_booked"]
    assert out["summary"]["by_verdict"] == {"booked": 1, "not_booked": 1}
    assert out["summary"]["not_booked_total"] == [{"currency": "AED", "amount": 105.0}]
    assert out["folder"] == "Bills" and scanned.call_args.args[0] == 7
    assert "books_incomplete" not in out and "not_checked" not in out


def test_an_incomplete_books_listing_and_unread_leftovers_are_said_plainly(connected):
    with patch.object(actions_tool, "_read_all", return_value=([read("a.pdf", "A1")], ["gd_late"])), \
            patch.object(actions_tool, "scan_bills", return_value=Scan(bills=[], complete=False, why_incomplete="time ran out")):
        out = actions_tool.check_bills({"store": "gdrive", "file_ids": ["gd_a", "gd_late"]}, ctx())
    assert "time ran out" in out["books_incomplete"] and out["not_checked"] == ["gd_late"]


def test_more_than_one_organization_needs_a_choice_and_a_foreign_one_is_refused(connected):
    with pytest.raises(ToolInputError, match="organization_id"):
        actions_tool.check_bills({"store": "gdrive", "file_ids": ["gd_a"]}, ctx(orgs=(7, 8)))
    with pytest.raises(ToolInputError, match="not selected"):
        actions_tool.check_bills({"store": "gdrive", "file_ids": ["gd_a"], "organization_id": 99}, ctx(orgs=(7, 8)))


def test_a_store_that_is_not_connected_is_refused(connected):
    with pytest.raises(ToolInputError, match="store must be"):
        actions_tool.check_bills({"store": "sharepoint", "file_ids": ["sp_a"]}, ctx())


def test_an_empty_folder_returns_a_note_and_reads_nothing(connected):
    with patch.object(actions_tool, "_folder_files", return_value=([], "Empty", False)), \
            patch.object(actions_tool, "_read_all") as reads:
        out = actions_tool.check_bills({"store": "gdrive", "folder_id": "gd_f"}, ctx())
    assert out["files"] == 0 and not reads.called


def test_files_are_read_in_batches_of_five_and_the_cap_leaves_the_rest(connected):
    calls = []

    def fake_read(params, c, ids, fetch):
        calls.append(params["file_ids"])
        return {"files": [read(f"{i}.pdf", i, fid=i) for i in params["file_ids"]]}

    ids = [f"gd_{n}" for n in range(30)]
    with patch.object(actions_tool.reading, "read_files", side_effect=fake_read):
        entries, left = actions_tool._read_all("gdrive", ids, ctx())
    assert [len(c) for c in calls] == [5] * 5 and len(entries) == 25 and left == ids[25:]


def test_a_single_file_answer_is_taken_as_one_entry(connected):
    with patch.object(actions_tool.reading, "read_files", return_value=read("a.pdf", "S1", fid="gd_1")):
        entries, left = actions_tool._read_all("gdrive", ["gd_1"], ctx())
    assert len(entries) == 1 and entries[0]["filename"] == "a.pdf" and left == []
