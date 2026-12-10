"""files_draft_bill: a draft supplier bill from a file in a connected store. Accutax runs on an httpx mock transport;
the store, the file reader and the books are patched. No network, no model."""
from __future__ import annotations

import json
import time
from unittest.mock import patch

import httpx
import pytest

from gemini_brain.accutax_api.client import AccutaxClient, AccutaxCredential
from gemini_brain.actions import pending
from gemini_brain.agent import tools
from gemini_brain.billing import bill
from gemini_brain.config.settings import settings
from gemini_brain.files import actions_tool
from gemini_brain.invoicing import confirm, lookups
from gemini_brain.semantic.catalog import ToolInputError
from gemini_brain.vat_review.scan import Scan

TOKEN = "tok"
SUPPLIERS = [{"id": 31, "name": "Falcon Office Supplies LLC", "trn_number": "100200300400003", "email": "a@f.ae",
              "currency": "AED", "contact_type_id": 5},
             {"id": 32, "name": "Falcon Stationery", "trn_number": "", "contact_type_id": 5}]
ITEMS = [{"id": 10, "name": "A4 paper", "number": "P-1"}, {"id": 99, "name": "Imported document line", "number": "IMPORTED-LINE"}]
RATES = [{"id": 7, "name": "VAT 5% purchases", "tax_rate": 5, "tax_type": "standard", "rate_type": "purchase",
          "is_active": True, "is_default": True},
         {"id": 8, "name": "VAT 5% sales", "tax_rate": 5, "tax_type": "standard", "rate_type": "sales", "is_active": True}]


class FakeAccutax:
    def __init__(self):
        self.calls, self.posted = [], []
        self.suppliers, self.items, self.rates = SUPPLIERS, ITEMS, RATES

    def handler(self, request):
        path = request.url.path
        self.calls.append((request.method, path, dict(request.url.params)))
        ok = lambda data: httpx.Response(200, json={"error": False, "code": 200, "data": data})
        if path == "/contact/list_filter":
            return ok({"data": self.suppliers, "totalCount": len(self.suppliers)})
        if path == "/item/list":
            return ok(self.items)
        if path == "/tax-rate/list":
            return ok(self.rates)
        if path == "/expense/create":
            self.posted.append(json.loads(request.content))
            return ok({"id": 555})
        return httpx.Response(404, json={"message": "nope"})

    def client(self, credential, org):
        return AccutaxClient(credential, org, base_url="http://accutax.test", transport=httpx.MockTransport(self.handler))


@pytest.fixture
def accutax(monkeypatch, tmp_path):
    lookups.reset_cache()
    fake = FakeAccutax()
    monkeypatch.setattr(bill, "client_for", fake.client)
    monkeypatch.setattr(confirm, "client_for", fake.client)
    monkeypatch.setattr(settings, "pending_action_dir", str(tmp_path / "pending"))
    monkeypatch.setattr(settings, "agent_audit_log", str(tmp_path / "audit.jsonl"))
    monkeypatch.setattr(settings, "accutax_app_url", "https://app.accutax.test")
    monkeypatch.setattr(settings, "ai_write_actions_enabled", True)
    monkeypatch.setattr(settings, "ai_write_users", "")
    monkeypatch.setattr(settings, "ai_write_tools", "files_draft_bill")
    pending.reset_dir_cache()
    yield fake
    pending.reset_dir_cache()


def ctx(session="s1"):
    return tools.ToolContext(organization_ids=[24], subject="t", deadline=time.monotonic() + 60, user_id=501,
                             session_id=session, accutax=AccutaxCredential(TOKEN), write_actions=True)


def entry(number="FOS-1187", vendor="Falcon Office Supplies LLC", trn="100200300400003", net=3500.0, vat=175.0,
          total=3675.0, items=None, doc_type="tax_invoice", date="2026-11-18", due="2026-12-18", **extra):
    fields = {"document_type": doc_type, "vendor_name": vendor, "vendor_tax_id": trn, "document_number": number,
              "date": date, "due_date": due, "currency": "AED", "subtotal": net, "tax_total": vat, "grand_total": total,
              "tax_rate_percent": 5.0, **extra}
    return {"read": True, "filename": "Falcon_Invoice.pdf", "file_id": "gd_1", "fields": fields,
            **({"items": items, "items_total": len(items)} if items is not None else {})}


LINES = [{"description": "A4 paper", "quantity": 100, "rate": 25.0, "amount": 2500.0},
         {"description": "Toner cartridges", "quantity": 4, "rate": 250.0, "amount": 1000.0}]


@pytest.fixture
def store():
    with patch.object(actions_tool, "_stores_for", return_value=["gdrive"]), \
            patch.object(actions_tool, "_module", return_value=(None, type("C", (), {"download": None})(),
                                                                 type("S", (), {"ids": None})())):
        yield


def run(params=None, books=(), read=None, session="s1", complete=True):
    read = read if read is not None else entry(items=LINES)
    with patch.object(bill.reading, "read_files", return_value=read), \
            patch.object(bill, "scan_bills", return_value=Scan(bills=list(books), complete=complete)):
        return tools.execute("files_draft_bill", {"store": "gdrive", "file_id": "gd_1", **(params or {})}, ctx(session))


# ---- lines and totals (pure) ---------------------------------------------------------------------------------------

def test_the_files_lines_are_used_and_vat_is_split_to_the_files_vat():
    built = bill.build_lines(entry(items=LINES))
    assert built["mode"] == "lines" and [r["net"] for r in built["lines"]] == [2500.0, 1000.0]
    assert round(sum(r["tax"] for r in built["lines"]), 2) == 175.0 and built["total"] == 3675.0
    assert [r["tax"] for r in built["lines"]] == [125.0, 50.0]


def test_vat_rounding_never_loses_a_fils():
    three = [{"description": f"x{i}", "quantity": 1, "rate": 33.33, "amount": 33.33} for i in range(3)]
    built = bill.build_lines(entry(net=99.99, vat=5.0, total=104.99, items=three))
    assert round(sum(r["tax"] for r in built["lines"]), 2) == 5.0 and built["total"] == 104.99


def test_lines_that_do_not_add_up_fall_back_to_one_line_with_a_warning():
    built = bill.build_lines(entry(items=[{"description": "x", "quantity": 1, "rate": 10.0, "amount": 10.0}]))
    assert built["mode"] == "single_line" and built["lines"][0]["net"] == 3500.0
    assert "did not add up" in built["warnings"][0]


def test_no_lines_means_one_line_and_no_vat_amount_is_taken_from_the_total():
    built = bill.build_lines(entry(vat=None, total=3675.0))
    assert built["mode"] == "single_line" and built["tax"] == 175.0 and any("no VAT amount" in w for w in built["warnings"])


def test_a_file_whose_figures_do_not_add_up_is_refused():
    out = bill.build_lines(entry(total=4000.0))
    assert "do not add up" in out["error"]
    assert "could not be read" in bill.build_lines(entry(net=None, vat=None, total=None))["error"]


def test_purchase_rate_prefers_a_purchase_rate_and_says_when_it_used_a_sales_one():
    rates = [lookups.TaxRate(8, "5 sales", 5.0, "standard", "sales", False), lookups.TaxRate(7, "5 buy", 5.0, "standard", "purchase", False)]
    assert bill.purchase_rate(rates, 5.0, False)[0].id == 7
    only_sales = bill.purchase_rate(rates[:1], 5.0, False)
    assert only_sales[0].id == 8 and only_sales[1] is False
    assert bill.purchase_rate(rates, 18.0, False) == (None, False)


# ---- the tool ------------------------------------------------------------------------------------------------------

def test_a_draft_is_prepared_with_a_card_and_nothing_is_written(accutax, store):
    c = ctx()
    with patch.object(bill.reading, "read_files", return_value=entry(items=LINES)), \
            patch.object(bill, "scan_bills", return_value=Scan(bills=[], complete=True)):
        out, ok = tools.execute("files_draft_bill", {"store": "gdrive", "file_id": "gd_1"}, c)
    assert ok and out["status"] == "draft_ready" and (out["subtotal"], out["vat"], out["total"]) == ("3,500.00", "175.00", "3,675.00")
    assert out["supplier"] == "Falcon Office Supplies LLC" and out["lines_from"] == "lines"
    assert "100200300400003" not in json.dumps(out) and "a@f.ae" not in json.dumps(out)
    action = pending.get_for(out["draft_id"], user_id=501)
    p = action.payload
    assert (p["expense_type"], p["is_draft"], p["contact_id"], p["receipt_number"]) == ("BILL", True, 31, "FOS-1187")
    assert [i["items_id"] for i in p["items"]] == [10, 99] and p["items"][0]["tax_rate_id"] == 7
    assert [(i["line_amount"], i["tax_amount"]) for i in p["items"]] == [(2500.0, 125.0), (1000.0, 50.0)]
    assert "currency_code" not in p and p["amounts_are"] == "exclusive"
    assert c.cards[0]["type"] == "sales_document_draft" and action.view["party_label"] == "Supplier"
    assert not accutax.posted and not any(m == "POST" for m, *_ in accutax.calls)
    assert any("Imported document line" in w for w in out["warnings"])


def test_confirm_posts_a_draft_bill_once_and_returns_its_link(accutax, store):
    out, _ = run()
    done = confirm.confirm(out["draft_id"], user_id=501, organization_id=24, credential=AccutaxCredential(TOKEN), expected_version=1)
    assert done.status == "done"
    assert done.result == {"record_id": 555, "number": "FOS-1187", "url": "https://app.accutax.test/expenses/edit-expense/555"}
    assert len(accutax.posted) == 1 and accutax.posted[0]["is_draft"] is True
    with pytest.raises(pending.ActionStateError):
        confirm.confirm(out["draft_id"], user_id=501, organization_id=24, credential=AccutaxCredential(TOKEN))
    assert len(accutax.posted) == 1


def test_a_payload_that_is_not_a_draft_bill_is_never_posted(accutax, store):
    out, _ = run()
    action = pending.get_for(out["draft_id"], user_id=501)
    action.payload["is_draft"] = False
    pending._write(action)
    done = confirm.confirm(out["draft_id"], user_id=501, organization_id=24, credential=AccutaxCredential(TOKEN))
    assert done.status == "failed" and not accutax.posted


def test_a_bill_already_in_the_books_is_not_drafted(accutax, store):
    books = [{"document_number": "FOS-1187", "vendor_name": "Falcon Office Supplies", "net_purchases": 3500.0,
              "input_vat": 175.0, "document_date": "2026-11-18", "status": "posted"}]
    out, ok = run(books=books)
    assert ok and out["status"] == "already_in_books" and "Nothing was prepared" in out["note"]
    assert not any(pending._dir().glob("act_*.json"))


def test_statements_credit_notes_unnumbered_and_unreadable_files_are_refused(accutax, store):
    assert run(read=entry(doc_type="statement"))[0]["status"] == "not_a_bill"
    assert run(read=entry(original_invoice_reference="INV-1"))[0]["status"] == "credit_note"
    assert run(read=entry(number=None))[0]["status"] == "no_number"
    assert run(read={"read": False, "filename": "x.pdf", "note": "Scan too poor."})[0]["status"] == "not_read"
    assert run(read=entry(total=9999.0))[0]["status"] == "totals_differ"


def test_an_unknown_supplier_is_not_guessed_and_close_names_are_offered(accutax, store):
    accutax.suppliers = [SUPPLIERS[1], {"id": 33, "name": "Falcon Supplies", "contact_type_id": 5}]
    out, _ = run(read=entry(vendor="Falcon Trading", trn="999"))
    assert out["status"] == "choose_supplier"
    assert sorted(c["supplier_id"] for c in out["candidates"]) == [32, 33]
    accutax.suppliers = []
    out, _ = run()
    assert out["status"] == "supplier_not_found" and "Nothing was prepared" in out["note"]


def test_the_suppliers_tax_number_picks_the_supplier_even_when_names_differ(accutax, store):
    out, _ = run(read=entry(vendor="Falcon Office Supp."))
    assert out["status"] == "draft_ready" and out["supplier"] == "Falcon Office Supplies LLC"
    assert any("drafted under" in w for w in out["warnings"])


def test_a_picked_supplier_id_is_used_and_a_foreign_one_is_refused(accutax, store):
    accutax.suppliers = [SUPPLIERS[1]]
    out, _ = run(read=entry(vendor="Falcon Stationery Trading", trn="999"), params={"supplier_id": 32})
    assert out["status"] == "draft_ready"
    out, ok = run(params={"supplier_id": 12345})
    assert not ok and "not a supplier" in out["error"]


def test_asking_again_replaces_the_waiting_card_and_a_saved_one_is_not_repeated(accutax, store):
    first, _ = run()
    second, _ = run()
    assert pending.get_for(first["draft_id"], user_id=501).status == pending.DISCARDED
    confirm.confirm(second["draft_id"], user_id=501, organization_id=24, credential=AccutaxCredential(TOKEN))
    third, _ = run()
    assert third["status"] == "already_saved"


def test_missing_tax_rate_and_item_are_said_in_warnings_and_vat_amount_is_kept(accutax, store):
    accutax.rates, accutax.items = [], []
    out, _ = run()
    assert out["status"] == "draft_ready" and any("tax rate" in w for w in out["warnings"])
    assert any("Accutax may ask for an item" in w for w in out["warnings"])
    p = pending.get_for(out["draft_id"], user_id=501).payload
    assert p["items"][0]["tax_rate_id"] is None and p["items"][0]["tax_amount"] == 125.0


def test_a_foreign_currency_bill_carries_its_currency_and_an_incomplete_books_list_is_warned(accutax, store):
    out, _ = run(read=entry(items=LINES, currency="USD"), complete=False)
    p = pending.get_for(out["draft_id"], user_id=501).payload
    assert p["currency_code"] == "USD" and any("duplicate could not be ruled out" in w for w in out["warnings"])


def test_the_tool_is_a_switched_off_write_tool_until_it_is_named(accutax, monkeypatch):
    from gemini_brain import actions

    def offered():
        with patch.object(actions_tool, "_stores_for", return_value=["gdrive"]),                 patch.object(tools, "_write_allowed", wraps=tools._write_allowed):
            return "files_draft_bill" in [s["toolSpec"]["name"] for s in tools.specs(ctx())]

    monkeypatch.setattr(settings, "ai_write_tools", "")
    assert not actions.tool_enabled("files_draft_bill") and actions.tool_enabled("draft_sales_document")
    assert not offered()
    monkeypatch.setattr(settings, "ai_write_tools", "files_draft_bill")
    assert actions.tool_enabled("files_draft_bill") and offered()
    with patch.object(actions_tool, "_stores_for", return_value=[]):
        assert "files_draft_bill" not in [s["toolSpec"]["name"] for s in tools.specs(ctx())]


def test_a_wrong_store_is_refused(accutax):
    with patch.object(actions_tool, "_stores_for", return_value=["gdrive"]):
        out, ok = tools.execute("files_draft_bill", {"store": "sharepoint", "file_id": "sp_1"}, ctx())
    assert not ok and "store must be" in out["error"]
