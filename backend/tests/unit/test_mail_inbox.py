"""The Accutax inbox for the agent and the AP bot (mail connector plan, phase 1): how a document is described, the
list_inbox_documents and read_inbox_document tools, and the "received but not recorded" check. The database is faked."""
from __future__ import annotations

import datetime as dt
import json
import time
from unittest.mock import patch

import pytest

from gemini_brain.agent import tools as agent_tools
from gemini_brain.bots import agents, ap_engine
from gemini_brain.bots import inbox as bots_inbox
from gemini_brain.mail_inbox import documents, scan, tool
from gemini_brain.semantic.catalog import ToolInputError

ENGINE = agents.get("ap").engine

NOW = dt.datetime(2026, 11, 25, 9, 0, tzinfo=dt.timezone.utc)
OCR = {"vendorName": "DEWA", "invoiceNumber": "INV-1042", "date": "2026-11-10", "currency": "AED",
       "subtotal": "1,000.00", "taxTotal": 50, "grandTotal": 1050, "trn": "100000000000003",
       "items": [{"description": "Electricity", "quantity": 1, "unitPrice": 1000, "total": 1000}]}


def row(id_, *, org=1, days=5, status="processed", expense_id=None, metadata=None, attachments=None,
        sender="billing@dewa.gov.ae", channel="EMAIL", subject="Your invoice", archived=False):
    if attachments is None:
        attachments = [{"id": id_ * 10, "filename": "inv.pdf", "mime_type": "application/pdf", "doc_type": None,
                        "ocr_status": "done", "ocr_result": OCR, "expense_id": None}]
    return {"id": id_, "organization_id": org, "channel": channel, "sender_email": sender, "subject": subject,
            "status": status, "expense_id": expense_id, "metadata": metadata, "archived_at": NOW if archived else None,
            "reviewed_at": None, "received_at": NOW - dt.timedelta(days=days), "attachments": json.dumps(attachments)}


class FakeDb:
    """fetch and recorded_numbers from plain lists, with the same org filter as the SQL."""

    def __init__(self, rows=(), books=()):
        self.rows = list(rows)
        self.books = dict(books)  # (org, normalized number) -> expense id
        self.fetches = []

    def fetch(self, org_ids, *, since, document_ids=None, limit=documents.MAX_ROWS):
        self.fetches.append(list(org_ids))
        out = [r for r in self.rows if r["organization_id"] in org_ids and r["received_at"] >= since
               and (document_ids is None or r["id"] in document_ids)]
        return out[:limit], len(out) <= limit

    def recorded(self, pairs):
        return {p: self.books[p] for p in pairs if p in self.books}


@pytest.fixture
def db():
    fake = FakeDb()
    with patch.object(documents, "fetch", fake.fetch), patch.object(documents, "recorded_numbers", fake.recorded), \
            patch.object(tool, "_since", lambda days: NOW - dt.timedelta(days=days)):
        yield fake


# ---- describing a document ----------------------------------------------------------------------------------------

def test_fields_from_ocr():
    f = documents.fields_from_ocr(OCR)
    assert f == {"supplier": "DEWA", "supplier_trn": "100000000000003", "number": "INV-1042", "date": "2026-11-10",
                 "currency": "AED", "subtotal": 1000.0, "vat": 50.0, "total": 1050.0}
    assert documents.fields_from_ocr({"vendorName": "N/A", "invoiceNumber": "N/A"}) is None
    assert documents.fields_from_ocr(None) is None
    assert documents.fields_from_ocr(json.dumps(OCR))["number"] == "INV-1042"


def test_normalize_number():
    assert documents.normalize_number("INV-1042") == documents.normalize_number(" inv 1042 ") == "inv1042"
    assert documents.normalize_number("--") is None


def test_shape_bill_open_with_domain_only():
    d = documents.shape(row(1))
    assert d["kind"] == "bill" and d["state"] == "open"
    assert d["sender_domain"] == "dewa.gov.ae"
    assert "billing@" not in json.dumps(d)  # never the full address
    assert d["files"][0]["fields"]["total"] == 1050.0
    assert "items" not in d["files"][0]


def test_shape_kinds_and_states():
    assert documents.shape(row(1, metadata={"document_kind": "bank_statement"}))["kind"] == "bank_statement"
    assert documents.shape(row(1, metadata={"document_kind": "supplier_statement"}))["kind"] == "supplier_statement"
    assert documents.shape(row(1, metadata={"forwarding_confirmation": {"code": "1"}}))["kind"] == "forwarding_confirmation"
    assert documents.shape(row(1, attachments=[]))["kind"] == "no_file"
    dup = row(1, metadata={"duplicate_of": [{"filename": "inv.pdf", "upload_id": 7}]})
    assert documents.shape(dup)["kind"] == "duplicate" and documents.shape(dup)["duplicate_of"] == [7]
    assert documents.shape(row(1, expense_id=55))["state"] == "recorded"
    assert documents.shape(row(1, metadata={"created_as": "bill"}))["state"] == "recorded"
    assert documents.shape(row(1, status="rejected"))["state"] == "rejected"
    assert documents.shape(row(1, archived=True))["state"] == "archived"


def test_shape_whatsapp_has_no_sender():
    d = documents.shape(row(1, channel="WHATSAPP", sender=None))
    assert d["channel"] == "whatsapp" and d["sender_domain"] is None


def test_shape_einvoice():
    meta = {"einvoice": {"number": "E-9", "issue_date": "2026-11-01", "currency": "AED",
                         "totals": {"net": 300, "tax": 15, "payable": 315}}}
    d = documents.shape(row(1, channel="EINVOICE", metadata=meta, attachments=[]))
    assert d["kind"] == "bill"
    assert d["einvoice"]["total"] == 315.0 and documents.numbers_of(d) == {"e9"}


def test_inbox_url():
    with patch.object(documents.settings, "accutax_app_url", "https://app.example/"):
        assert documents.inbox_url(12) == "https://app.example/inbox?doc=12"
        assert bots_inbox.inbox_doc_url(12) == "https://app.example/inbox?doc=12"


# ---- the agent tools ----------------------------------------------------------------------------------------------

def test_list_filters_counts_and_hint(db):
    db.rows = [row(1, days=2), row(2, days=3, expense_id=9), row(3, days=4, metadata={"document_kind": "bank_statement"}),
               row(4, days=50), row(5, org=2, days=1)]
    db.books = {(1, "inv1042"): 77}
    out = tool.run_list({"state": "open", "kind": "bill"}, organization_ids=[1])
    assert out["documents_in_period"] == 3  # 30 days, org 1 only
    assert out["counts"]["by_state"] == {"open": 2, "recorded": 1}
    assert [d["document_id"] for d in out["documents"]] == [1]
    assert out["documents"][0]["same_number_in_books"] == 77
    assert db.fetches == [[1]]


def test_list_input_checks(db):
    with pytest.raises(ToolInputError):
        tool.run_list({"state": "lost"}, organization_ids=[1])
    with pytest.raises(ToolInputError):
        tool.run_list({"days": "many"}, organization_ids=[1])
    db.rows = [row(i, days=1) for i in range(1, 80)]
    out = tool.run_list({"limit": 500}, organization_ids=[1])
    assert len(out["documents"]) == tool.MAX_LIMIT and out["more"] == 79 - tool.MAX_LIMIT


def test_list_unavailable():
    def boom(*a, **k):
        raise documents.InboxUnavailable("no table")
    with patch.object(documents, "fetch", boom):
        out = tool.run_list({}, organization_ids=[1])
    assert out["available"] is False


def test_read_document_scoped(db):
    db.rows = [row(1), row(2, org=2)]
    out = tool.run_read({"document_id": 1}, organization_ids=[1])
    assert out["document"]["files"][0]["items"][0]["description"] == "Electricity"
    with pytest.raises(ToolInputError):  # another organization's document looks like a missing one
        tool.run_read({"document_id": 2}, organization_ids=[1])
    with pytest.raises(ToolInputError):
        tool.run_read({"document_id": "x"}, organization_ids=[1])


def _ctx(**kw):
    return agent_tools.ToolContext(organization_ids=[1], subject="u", deadline=time.monotonic() + 30, **kw)


def test_agent_offers_and_scopes_inbox_tools(db):
    db.rows = [row(1), row(2, org=2)]
    with patch.object(agent_tools, "get_catalog", side_effect=RuntimeError("no cube")):
        names = [s["toolSpec"]["name"] for s in agent_tools.specs(_ctx())]
    assert {"list_inbox_documents", "read_inbox_document"} <= set(names)
    res, ok = agent_tools.execute("list_inbox_documents", {"organization_ids": [2]}, _ctx())
    assert not ok and "not selected" in res["error"]
    res, ok = agent_tools.execute("list_inbox_documents", {}, _ctx())
    assert ok and [d["document_id"] for d in res["documents"]] == [1]


def test_agent_inbox_tools_switch_off(db):
    with patch.object(agent_tools.settings, "mail_inbox_tools_enabled", False), \
            patch.object(agent_tools, "get_catalog", side_effect=RuntimeError("no cube")):
        names = [s["toolSpec"]["name"] for s in agent_tools.specs(_ctx())]
        res, ok = agent_tools.execute("list_inbox_documents", {}, _ctx())
    assert "list_inbox_documents" not in names and not ok


def test_ap_profile_has_inbox_tools():
    from gemini_brain.agent import profiles
    ap = profiles.get("ap")
    assert ap.allows("list_inbox_documents") and ap.allows("read_inbox_document")


# ---- the AP bot check ---------------------------------------------------------------------------------------------

def test_not_recorded_items(db):
    db.rows = [
        row(1, days=5),                                                     # flagged
        row(2, days=1),                                                     # too new
        row(3, days=6, expense_id=4),                                       # recorded
        row(4, days=6, metadata={"document_kind": "bank_statement"}),       # statement
        row(5, days=20, attachments=[{"id": 50, "filename": "x.pdf", "ocr_status": "skipped"}]),  # flagged, no OCR
        row(6, days=8, attachments=[{"id": 60, "filename": "y.pdf", "ocr_status": "done",
                                     "ocr_result": {**OCR, "invoiceNumber": "A-7"}}]),  # entered by hand
        row(7, days=6, status="rejected"),                                  # rejected
    ]
    db.books = {(1, "a7"): 99}
    items, read, complete = scan.not_recorded_items(1, min_days=3, lookback_days=90, now=NOW)
    assert read == 7 and complete
    by_doc = {i["bill"]["inbox_id"]: i for i in items}
    assert set(by_doc) == {1, 5}
    one = by_doc[1]
    assert one["key"] == "inbox:1:1" and one["rule"] == scan.RULE and one["severity"] == "medium"
    assert one["why"] == "Bill INV-1042 from DEWA for AED 1,050.00 arrived in the inbox 5 days ago and has not been recorded."
    assert by_doc[5]["severity"] == "high"
    assert by_doc[5]["why"].startswith("A bill from dewa.gov.ae arrived in the inbox 20 days ago")


def test_ap_engine_inbox_call(db):
    r = row(1)
    r["received_at"] = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=5, hours=1)
    db.rows = [r]
    calls = ENGINE.calls(["bill_not_recorded"], "balanced")
    assert calls == [{"kind": "inbox", "side": "purchases", "min_days": ap_engine.NOT_RECORDED_DAYS["balanced"]}]
    res = ENGINE.run(calls[0], org_ids=[1], period=None, subject="u", deadline=time.monotonic() + 30)
    assert res["findings_by_rule"] == {"received_not_recorded": 1}
    detail = ENGINE.detail(res["findings"][0], "purchases")
    assert detail["bills"][0]["inbox_id"] == 1 and detail["bills"][0]["days_waiting"] == 5


def test_ap_engine_inbox_unavailable():
    def boom(*a, **k):
        raise documents.InboxUnavailable("no table")
    with patch.object(documents, "fetch", boom):
        res = ENGINE.run({"kind": "inbox", "side": "purchases", "min_days": 3}, org_ids=[1], period=None,
                         subject="u", deadline=time.monotonic() + 30)
    assert res["findings"] == [] and res["organizations"][0]["complete"] is False


def test_ap_engine_inbox_switch_off():
    with patch.object(ap_engine.settings, "mail_inbox_tools_enabled", False):
        assert ENGINE.calls(["bill_not_recorded"], "balanced") == []


def test_ap_watch_registered():
    ap = agents.get("ap")
    w = next(w for w in ap.watches if w.id == "bill_not_recorded")
    assert w.rules == ("received_not_recorded",) and w.kind == "state"
    assert ap.copy["rule_titles"]["received_not_recorded"] == "Bill received but not recorded"


def test_bots_inbox_card_links_to_inbox_document():
    finding = {"rule": "received_not_recorded", "state": "new", "bot_id": "b1",
               "detail": {"side": "purchases", "bills": [{"id": None, "inbox_id": 12}]}}
    with patch.object(documents.settings, "accutax_app_url", "https://app.example"):
        card = bots_inbox.enrich(finding, agent="ap")
    assert card["detail"]["bills"][0]["url"] == "https://app.example/inbox?doc=12"

