"""The chat home's glance: sums in one currency, never across currencies, and one failed part leaves the rest."""
from gemini_brain.api import glance_routes as g


def _cash_rows(*rows):
    return lambda orgs, subject: list(rows)


def test_sums_when_one_currency(monkeypatch):
    monkeypatch.setattr(g, "_cash", _cash_rows(
        {"organization_id": 1, "currency": "AED", "opening_cash": "100.50", "overdue_receivables": "10", "overdue_payables": "5"},
        {"organization_id": 2, "currency": "AED", "opening_cash": "200", "overdue_receivables": "0", "overdue_payables": "1.25"}))
    monkeypatch.setattr(g, "_vat", lambda orgs, subject: [
        {"organization_id": 1, "net_vat_payable": 30.0, "due_date": "2026-12-28", "days_to_due": 11, "period": {"start": "a", "end": "b"}},
        {"organization_id": 2, "net_vat_payable": -5.0, "due_date": "2027-01-28", "days_to_due": 42}])
    body = g.build([1, 2], "t")
    assert body["cash"]["cash"] == "300.50"
    assert body["cash"]["overdue_receivables"] == "10"
    assert body["cash"]["overdue_payables"] == "6.25"
    assert body["cash"]["mixed_currencies"] is False
    assert body["vat"]["net_vat_payable"] == "25.0"
    assert body["vat"]["due_date"] == "2026-12-28"
    assert body["errors"] == []


def test_never_adds_different_currencies(monkeypatch):
    monkeypatch.setattr(g, "_cash", _cash_rows(
        {"organization_id": 1, "currency": "AED", "opening_cash": "100"},
        {"organization_id": 2, "currency": "USD", "opening_cash": "50"}))
    monkeypatch.setattr(g, "_vat", lambda orgs, subject: [])
    body = g.build([1, 2], "t")
    assert body["cash"]["mixed_currencies"] is True
    assert body["cash"]["cash"] is None
    assert len(body["cash"]["organizations"]) == 2


def test_one_failed_part_keeps_the_other(monkeypatch):
    def boom(orgs, subject):
        raise RuntimeError("cube down")
    monkeypatch.setattr(g, "_cash", boom)
    monkeypatch.setattr(g, "_vat", lambda orgs, subject: [{"organization_id": 1, "net_vat_payable": 1.0}])
    body = g.build([1], "t")
    assert body["cash"] is None
    assert body["vat"]["net_vat_payable"] == "1.0"
    assert body["errors"] == ["cash"]
