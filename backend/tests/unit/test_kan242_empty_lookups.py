"""KAN-242: a wrong filter value read as "none in the books", and an account total read as one journal entry."""
import time

import pytest

from gemini_brain.agent import loop
from gemini_brain.policy.claim_check import claim_issues, lookup_problems
from gemini_brain.semantic import cube_client, list_documents, query_metrics
from gemini_brain.semantic.catalog import ToolInputError, parse_meta

from tests.unit.test_agent import META, ORGS, FakeAdapter, agent, final, tool_use  # noqa: F401
from tests.unit.test_list_documents import _view

CATALOG = parse_meta({"cubes": [
    _view("ledger", "flow", ["debit", "credit", "net_movement", "journal_count", "line_count"],
          ["transaction_date", "journal_number", "journal_id", "source_type", "account_code", "account_name",
           "account_type", "account_sub_type", "journal_description", "line_description"], "ledger.transaction_date"),
    _view("sales", "flow", ["net_sales", "output_vat", "invoice_count"],
          ["document_number", "document_date", "status", "customer_name"], "sales.document_date"),
]})
PERIOD = {"start": "2026-01-01", "end": "2026-11-30"}
BOOKS = [("Expense", "Cost of Sales", "Cost of Goods Sold"), ("Expense", "Operating Expense", "Rent"),
         ("Asset", "Current Asset", "Inventory Asset")]
Q2 = ("For journal entries dated 1 January 2026 to 30 November 2026: how many entries are there? Then show every line "
      "of the journal entry with the largest Cost of Goods Sold debit, with its number and date.")


@pytest.fixture
def cube(monkeypatch):
    """The query asked for returns nothing; the probe (a query without filters) returns the books' values."""
    seen = []

    def load(query, **_):
        seen.append(query)
        rows = []
        if "filters" not in query and "ledger.account_type" in query["dimensions"]:
            rows = [{"ledger.account_type": t, "ledger.account_sub_type": s, "ledger.account_name": n} for t, s, n in BOOKS]
        elif "filters" not in query:
            rows = [{"sales.status": "Paid"}, {"sales.status": "Pending"}]
        return cube_client.CubeResult(rows=rows, query=query, elapsed_ms=1)

    monkeypatch.setattr(cube_client, "load", load)
    for module in (query_metrics, list_documents):
        monkeypatch.setattr(module, "get_catalog", lambda *a: CATALOG)
    return seen


def _run(module, params):
    return module.run(params, organization_ids=[6], subject="t", deadline=time.monotonic() + 30)


def _ledger(member, value, operator="equals"):
    return {"view": "ledger", "measures": ["ledger.debit"], "period": PERIOD, "group_by": ["ledger.account_name"],
            "filters": [{"member": member, "operator": operator, "values": [value]}]}


# ── The tools say why a lookup is empty ──────────────────────────────────────

def test_a_sub_type_sent_as_a_type_is_named_as_the_wrong_filter(cube):
    out = _run(query_metrics, _ledger("ledger.account_type", "Cost of Sales"))
    assert out["row_count"] == 0
    assert "Filter ledger.account_sub_type equals 'Cost of Sales'" in out["filter_mistake"]
    assert any(n.startswith("WRONG FILTER") and "Asset, Expense" in n for n in out["notes"])
    assert cube[1]["timeDimensions"][0]["dateRange"] == ["2026-01-01", "2026-11-30"]


def test_another_case_and_an_account_name_are_corrected_too(cube):
    assert "is written 'Expense'" in _run(query_metrics, _ledger("ledger.account_type", "expense"))["filter_mistake"]
    out = _run(list_documents, {"type": "journal_lines", "period": PERIOD, "filters": [
        {"member": "ledger.account_type", "operator": "equals", "values": ["Cost of Goods Sold"]}]})
    assert "ledger.account_name" in out["filter_mistake"]


def test_a_value_that_is_only_absent_is_a_note_not_a_mistake(cube):
    out = _run(query_metrics, {"view": "sales", "measures": ["sales.net_sales"], "period": PERIOD,
                               "filters": [{"member": "sales.status", "operator": "equals", "values": ["Void"]}]})
    assert "filter_mistake" not in out
    assert any("Paid, Pending" in n for n in out["notes"])


def test_a_right_filter_with_no_rows_gets_no_note(cube):
    out = _run(query_metrics, _ledger("ledger.account_type", "Expense"))
    assert "filter_mistake" not in out and not any("holds these values" in n for n in out["notes"])


def test_the_empty_result_stands_when_the_values_cannot_be_read(cube, monkeypatch):
    first = cube_client.load

    def load(query, **kw):
        if "filters" not in query:
            raise cube_client.CubeError("down")
        return first(query, **kw)

    monkeypatch.setattr(cube_client, "load", load)
    out = _run(query_metrics, _ledger("ledger.account_type", "Cost of Sales"))
    assert out["row_count"] == 0 and "filter_mistake" not in out


def test_journal_lines_refuse_a_count_filter_and_explain_an_amount_filter(cube):
    with pytest.raises(ToolInputError, match="order by amount"):
        _run(list_documents, {"type": "journal_lines", "filters": [
            {"member": "ledger.journal_count", "operator": "equals", "values": ["900"]}]})
    out = _run(list_documents, {"type": "journal_lines", "period": PERIOD, "filters": [
        {"member": "ledger.debit", "operator": "equals", "values": ["9000000.50"]}]})
    assert list_documents.AMOUNT_FILTER_NOTE in out["notes"]


def test_ledger_totals_say_they_are_not_one_entry(monkeypatch, cube):
    monkeypatch.setattr(cube_client, "load", lambda q, **_: cube_client.CubeResult(
        rows=[{"ledger.debit": "9000000.50"}], query=q, elapsed_ms=1))
    params = {"view": "ledger", "measures": ["ledger.debit"], "period": PERIOD}
    assert query_metrics.LEDGER_TOTAL_NOTE in _run(query_metrics, params)["notes"]
    by_entry = _run(query_metrics, {**params, "group_by": ["ledger.journal_id"]})
    assert query_metrics.LEDGER_TOTAL_NOTE not in by_entry["notes"]


# ── The badge ────────────────────────────────────────────────────────────────

WRONG = {"tool": "query_metrics", "input": {"view": "ledger", "group_by": ["ledger.account_name"]},
         "result": {"rows": [], "filter_mistake": "'Cost of Sales' is a value of ledger.account_sub_type."}}
PNL = {"tool": "query_metrics", "input": {"view": "pnl"}, "result": {"rows": [{"pnl.cost_of_sales": "8800000.25"}]}}
DETAIL = {"tool": "query_metrics", "input": {"view": "pnl", "group_by": ["pnl.account_name"]},
          "result": {"rows": [{"pnl.account_name": "Cost of Goods Sold", "pnl.cost_of_sales": "8000000.75"}]}}
TOTAL = {"tool": "query_metrics", "input": {"view": "ledger"},
         "result": {"rows": [{"ledger.debit": "9000000.50", "ledger.journal_count": "900"}]}}
NO_LINES = {"tool": "list_documents", "input": {"type": "journal_lines"}, "result": {"rows": []}}
LINES = {"tool": "list_documents", "input": {"type": "journal_lines"}, "result": {"rows": [{"debit": "50000.25"}]}}


@pytest.mark.parametrize("data,flagged", [
    ([PNL, WRONG], True), ([WRONG, PNL], True), ([PNL, WRONG, DETAIL], False), ([PNL, DETAIL], False)])
def test_a_wrong_filter_is_flagged_until_a_later_lookup_finds_rows(data, flagged):
    issues = claim_issues("List each COGS account with its amount.", data, "No rows.")
    assert bool(issues) is flagged
    assert bool(lookup_problems("List each COGS account", data)) is flagged


@pytest.mark.parametrize("data,flagged", [([TOTAL], True), ([TOTAL, NO_LINES], True), ([TOTAL, LINES], False), ([], False)])
def test_a_largest_entry_needs_a_lookup_of_single_entries(data, flagged):
    assert bool(claim_issues(Q2, data, "It could not be retrieved.")) is flagged


@pytest.mark.parametrize("question,flagged", [
    ("What is our largest manual journal entry this year?", True),
    ("Show the biggest journal entry", True),
    ("Which month had the highest number of journal entries?", False),
    ("Which account has the largest balance by journal entries?", False),
    ("How many journal entries are there?", False)])
def test_only_questions_about_one_entry_need_that_lookup(question, flagged):
    assert bool(lookup_problems(question, [TOTAL])) is flagged


# ── The loop looks again once ────────────────────────────────────────────────

def _script(monkeypatch, results, steps):
    left = list(results)
    monkeypatch.setattr(loop.tools, "execute", lambda name, params, ctx: (left.pop(0)["result"], True))
    FakeAdapter.script = steps


def test_the_model_is_asked_once_to_correct_the_lookup(monkeypatch, agent):  # noqa: F811
    _script(monkeypatch, [WRONG, DETAIL], [
        tool_use("query_metrics", WRONG["input"]), final("There are no cost of sales accounts."),
        tool_use("query_metrics", DETAIL["input"], "t2"), final("Cost of Goods Sold: 8,000,000.75")])
    result = loop.run_agent("List each COGS account", ORGS, META)
    assert result.answer == "Cost of Goods Sold: 8,000,000.75"
    assert "claim_issues" not in result.verification
    assert "ledger.account_sub_type" in FakeAdapter.log[2]["last"]


def test_an_answer_still_wrong_after_that_goes_out_flagged(monkeypatch, agent):  # noqa: F811
    _script(monkeypatch, [WRONG], [tool_use("query_metrics", WRONG["input"]), final("There are none."), final("None.")])
    result = loop.run_agent("List each COGS account", ORGS, META)
    assert result.answer == "None." and FakeAdapter.step == 3
    assert "may be wrong" in result.verification["claim_issues"][0]
