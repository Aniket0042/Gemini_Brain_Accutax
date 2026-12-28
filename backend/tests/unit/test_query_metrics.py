"""query_metrics: tool input validation and query building against a fixed catalog."""
import datetime as dt
import time
from decimal import Decimal

import pytest

from gemini_brain.semantic import cube_client, query_metrics
from gemini_brain.semantic.catalog import ToolInputError, parse_meta

META = {"cubes": [
    {"name": "pnl", "type": "view", "description": "Profit and loss.",
     "meta": {"kind": "flow", "time_dimension": "pnl.transaction_date", "ai_context": "Revenue and profit."},
     "measures": [{"name": "pnl.revenue", "description": "Revenue"},
                  {"name": "pnl.net_profit", "description": "Net profit"},
                  {"name": "pnl.net_margin_pct", "description": "Net margin"}],
     "dimensions": [{"name": "pnl.organization_id"}, {"name": "pnl.organization_name"}, {"name": "pnl.currency"},
                    {"name": "pnl.transaction_date"}, {"name": "pnl.account_name"}]},
    {"name": "balance_sheet", "type": "view", "description": "Balances.",
     "meta": {"kind": "balance", "time_dimension": "balance_sheet.transaction_date",
              "always_group_by": ["balance_sheet.account_currency"]},
     "measures": [{"name": "balance_sheet.cash_and_bank"}],
     "dimensions": [{"name": "balance_sheet.organization_id"}, {"name": "balance_sheet.organization_name"},
                    {"name": "balance_sheet.currency"}, {"name": "balance_sheet.transaction_date"},
                    {"name": "balance_sheet.account_currency"}]},
    {"name": "receivables", "type": "view", "description": "Open invoices.", "meta": {"kind": "current"},
     "measures": [{"name": "receivables.overdue_amount"}],
     "dimensions": [{"name": "receivables.organization_id"}, {"name": "receivables.organization_name"},
                    {"name": "receivables.currency"}, {"name": "receivables.aging_bucket"}]},
    {"name": "gl_lines", "type": "cube", "measures": [], "dimensions": []},
    {"name": "broken", "type": "view", "meta": {"kind": "flow"}, "measures": [], "dimensions": []},
]}
CATALOG = parse_meta(META)


@pytest.fixture(autouse=True)
def _today(monkeypatch):
    monkeypatch.setattr(query_metrics.periods, "today_in", lambda tz: dt.date(2026, 10, 6))


def test_catalog_keeps_views_only_and_skips_bad_meta():
    assert sorted(CATALOG.views) == ["balance_sheet", "pnl", "receivables"]
    assert "pnl.organization_id" not in CATALOG.views["pnl"].dimensions


def test_demo_01_profit_margin_above_20_percent():
    query, view, note = query_metrics.build_query({
        "view": "pnl",
        "measures": ["pnl.net_margin_pct", "pnl.revenue", "pnl.net_profit"],
        "filters": [{"member": "pnl.net_margin_pct", "operator": "gt", "values": [20]}],
    }, CATALOG)
    assert query == {
        "measures": ["pnl.net_margin_pct", "pnl.revenue", "pnl.net_profit"],
        "dimensions": ["pnl.organization_id", "pnl.organization_name", "pnl.currency"],
        "filters": [{"member": "pnl.net_margin_pct", "operator": "gt", "values": ["20"]}],
        "limit": 50,
        "timeDimensions": [{"dimension": "pnl.transaction_date", "dateRange": ["2026-01-01", "2026-10-06"]}],
    }
    assert note == "Period: 2026-01-01 to 2026-10-06."


def test_balance_view_uses_as_of_and_groups_by_account_currency():
    query, _, note = query_metrics.build_query(
        {"view": "balance_sheet", "measures": ["balance_sheet.cash_and_bank"], "as_of": "2026-06-30"}, CATALOG)
    assert query["timeDimensions"] == [{"dimension": "balance_sheet.transaction_date",
                                        "dateRange": ["1900-01-01", "2026-06-30"]}]
    assert "balance_sheet.account_currency" in query["dimensions"]
    assert note == "Balances as of 2026-06-30."


def test_current_view_refuses_a_past_date():
    with pytest.raises(ToolInputError, match="current status only"):
        query_metrics.build_query({"view": "receivables", "measures": ["receivables.overdue_amount"],
                                   "period": {"preset": "last_year"}}, CATALOG)


@pytest.mark.parametrize("params,message", [
    ({"view": "gl_lines", "measures": ["gl_lines.revenue"]}, "Unknown view"),
    ({"view": "pnl", "measures": []}, "between 1 and"),
    ({"view": "pnl", "measures": ["pnl.ebitda"]}, "Unknown measure"),
    ({"view": "pnl", "measures": ["pnl.revenue"], "group_by": ["pnl.organization_id"]}, "Unknown dimension"),
    ({"view": "pnl", "measures": ["pnl.revenue"],
      "filters": [{"member": "pnl.organization_id", "operator": "equals", "values": ["99"]}]}, "Unknown filter member"),
    ({"view": "pnl", "measures": ["pnl.revenue"],
      "filters": [{"member": "pnl.revenue", "operator": "sql", "values": ["1"]}]}, "Unsupported operator"),
    ({"view": "pnl", "measures": ["pnl.revenue"], "filters": [{"member": "pnl.revenue", "operator": "gt"}]},
     "needs values"),
    ({"view": "pnl", "measures": ["pnl.revenue"], "period": {"preset": "fiscal_year"}}, "unknown period"),
    ({"view": "pnl", "measures": ["pnl.revenue"], "order": {"member": "pnl.account_name"}}, "order.member"),
    ({"view": "pnl", "measures": {"pnl.revenue": 1}}, "must be a list"),
])
def test_bad_tool_input_is_returned_to_the_model(params, message):
    with pytest.raises(ToolInputError, match=message):
        query_metrics.build_query(params, CATALOG)


def test_limit_is_capped():
    query, _, _ = query_metrics.build_query({"view": "pnl", "measures": ["pnl.revenue"], "limit": 10_000}, CATALOG)
    assert query["limit"] == query_metrics.MAX_LIMIT


def test_run_adds_notes_and_strings_for_decimals(monkeypatch):
    monkeypatch.setattr(query_metrics, "get_catalog", lambda *a, **k: CATALOG)
    seen = {}

    def fake_load(query, *, organization_ids, subject, deadline):
        seen.update(query=query, orgs=organization_ids)
        return cube_client.CubeResult(rows=[{"pnl.organization_id": Decimal("24"),
                                             "pnl.net_margin_pct": Decimal("100.0")}],
                                      query=query, elapsed_ms=5, last_refresh_time="t")

    monkeypatch.setattr(query_metrics.cube_client, "load", fake_load)
    out = query_metrics.run(
        {"view": "pnl", "measures": ["pnl.net_margin_pct"],
         "filters": [{"member": "pnl.net_margin_pct", "operator": "gt", "values": ["20"]}]},
        organization_ids=[24, 25], subject="u", deadline=time.monotonic() + 5)
    assert seen["orgs"] == [24, 25]
    assert out["rows"] == [{"pnl.organization_id": "24", "pnl.net_margin_pct": "100.0"}]
    assert query_metrics.MARGIN_NOTE in out["notes"] and query_metrics.CURRENCY_NOTE in out["notes"]


def test_period_ending_after_today_carries_a_warning_the_model_sees():
    # KAN-42: Fast mode gave no "period not complete" line for a quarter still running.
    _, _, note = query_metrics.build_query(
        {"view": "pnl", "measures": ["pnl.revenue"], "period": {"start": "2026-10-01", "end": "2026-12-31"}}, CATALOG)
    assert note.startswith("Period: 2026-10-01 to 2026-12-31.")
    assert "not complete" in note and "2026-10-06" in note


def test_complete_or_all_time_period_has_no_warning():
    _, _, done = query_metrics.build_query(
        {"view": "pnl", "measures": ["pnl.revenue"], "period": {"start": "2026-01-01", "end": "2026-09-30"}}, CATALOG)
    _, _, ytd = query_metrics.build_query({"view": "pnl", "measures": ["pnl.revenue"]}, CATALOG)
    _, _, all_time = query_metrics.build_query(
        {"view": "pnl", "measures": ["pnl.revenue"], "period": {"start": "1900-01-01", "end": "2100-12-31"}}, CATALOG)
    assert "not complete" not in done and "not complete" not in ytd and "not complete" not in all_time


def test_capped_ranking_says_its_sum_is_not_the_total(monkeypatch):
    # KAN-37: a top-3 call returned 3 rows and the model reported their sum as "how much we owe in total".
    monkeypatch.setattr(query_metrics, "get_catalog", lambda *a, **k: CATALOG)

    def fake_load(query, *, organization_ids, subject, deadline):
        rows = [{"receivables.aging_bucket": f"b{i}", "receivables.overdue_amount": Decimal(100 + i)} for i in range(3)]
        return cube_client.CubeResult(rows=rows, query=query, elapsed_ms=5, last_refresh_time="t")

    monkeypatch.setattr(query_metrics.cube_client, "load", fake_load)
    out = query_metrics.run(
        {"view": "receivables", "measures": ["receivables.overdue_amount"],
         "group_by": ["receivables.aging_bucket"], "limit": 3},
        organization_ids=[24], subject="u", deadline=time.monotonic() + 5)
    assert "totals" not in out
    assert any("not the total" in n and "no group_by" in n for n in out["notes"])


def test_sales_invoice_posting_to_cost_of_sales_is_tagged_normal():
    # KAN-39: the model called AED 3.3M of COGS posted from sales invoices "unusual" and "inflating" cost of sales.
    rows = [
        {"ledger.account_name": "Cost of Goods Sold", "ledger.source_type": "INCOME", "ledger.debit": "3277164.92"},
        {"ledger.account_name": "Cost of Sales - Services", "ledger.source_type": "income"},
        {"ledger.account_name": "Marketing", "ledger.source_type": "INCOME"},
        {"ledger.account_name": "Cost of Sales", "ledger.source_type": "EXPENSE"},
    ]
    assert query_metrics._tag_normal_cost_of_sales(rows) is True
    assert [r.get("posting") for r in rows] == ["normal", "normal", None, None]
    assert query_metrics._tag_normal_cost_of_sales([{"ledger.account_name": "Marketing",
                                                     "ledger.source_type": "INCOME"}]) is False


def test_empty_result_for_a_named_customer_says_search_the_other_side_then_not_found():
    # Live retest: "outstanding invoices for Zenith Polymers LLC" (no such customer) got "all invoices have been paid";
    # then "Zenith Contracting FZ-LLC" (a real customer) was searched among suppliers only and reported not found.
    query = {"filters": [{"member": "receivables.customer_name", "operator": "equals",
                          "values": ["Zenith Polymers LLC"]}]}
    note = query_metrics.empty_name_note(query, 0)
    assert "Zenith Polymers LLC" in note and "among customers" in note
    assert "search suppliers" in note and "too before you answer" in note
    assert "Only when both searches find nothing" in note
    assert "Never say that invoices are paid" in note
    vendor = {"filters": [{"member": "payables.vendor_name", "operator": "contains", "values": ["Zenith"]}]}
    assert "among suppliers" in query_metrics.empty_name_note(vendor, 0)
    assert "search customers" in query_metrics.empty_name_note(vendor, 0)
    assert query_metrics.empty_name_note(query, 3) is None
    assert query_metrics.empty_name_note({"filters": [{"member": "receivables.status", "operator": "equals",
                                                       "values": ["OPEN"]}]}, 0) is None
    assert query_metrics.empty_name_note({}, 0) is None


def test_tool_spec_lists_only_catalog_views():
    spec = query_metrics.tool_spec(CATALOG)["toolSpec"]
    assert spec["inputSchema"]["json"]["properties"]["view"]["enum"] == ["balance_sheet", "pnl", "receivables"]
    assert "measure pnl.revenue" in spec["description"]


FLAG_CATALOG = parse_meta({"cubes": [
    {"name": "inventory", "type": "view", "description": "Stock today.", "meta": {"kind": "current"},
     "measures": [{"name": "inventory.quantity_on_hand"}],
     "dimensions": [{"name": "inventory.organization_id"}, {"name": "inventory.organization_name"},
                    {"name": "inventory.currency"}, {"name": "inventory.item_name"},
                    {"name": "inventory.below_reorder_level",
                     "description": "yes when the quantity available is below the item's reorder level."}]}]})


@pytest.mark.parametrize("sent,expected", [("true", "yes"), ("True", "yes"), ("1", "yes"), ("false", "no"),
                                          ("FALSE", "no"), ("yes", "yes"), ("no", "no")])
def test_yes_no_flag_dimension_accepts_true_false(sent, expected):
    query, _, _ = query_metrics.build_query({
        "view": "inventory", "measures": ["inventory.quantity_on_hand"], "group_by": ["inventory.item_name"],
        "filters": [{"member": "inventory.below_reorder_level", "operator": "equals", "values": [sent]}],
    }, FLAG_CATALOG)
    assert query["filters"] == [{"member": "inventory.below_reorder_level", "operator": "equals", "values": [expected]}]


def test_other_dimensions_keep_their_values_untouched():
    query, _, _ = query_metrics.build_query({
        "view": "inventory", "measures": ["inventory.quantity_on_hand"],
        "filters": [{"member": "inventory.item_name", "operator": "equals", "values": ["true"]}],
    }, FLAG_CATALOG)
    assert query["filters"][0]["values"] == ["true"]


def test_negative_expense_gets_a_net_gain_note():
    note = query_metrics.negative_expense_note([{"pnl.non_operating_expenses": "-2651.93",
                                                 "pnl.operating_expenses": "434565.77"}])
    assert "net gain" in note and "non operating expenses -2651.93" in note and "operating expenses 434565.77" not in note
    assert query_metrics.negative_expense_note([{"pnl.operating_expenses": "434565.77"}]) is None
    assert query_metrics.negative_expense_note([{"pnl.net_profit": "-5"}]) is None


@pytest.mark.parametrize("raw, shown", [
    ("448203.20999999985", "448203.21"),
    (448203.20999999985, "448203.21"),
    ("-0.30000000000000004", "-0.3"),
    ("1234.56", "1234.56"),
    ("0.1234", "0.1234"),
    ("INV-0001", "INV-0001"),
])
def test_cell_text_drops_binary_float_noise(raw, shown):
    assert query_metrics.cell_text(raw) == shown


def test_grouped_result_counts_rows_above_zero():
    view = CATALOG.view("receivables")
    rows = [{"receivables.currency": "AED", "receivables.overdue_amount": "100"},
            {"receivables.currency": "AED", "receivables.overdue_amount": "50"},
            {"receivables.currency": "AED", "receivables.overdue_amount": "0"}]
    out = query_metrics.summarize(rows, {"measures": ["receivables.overdue_amount"]}, view, None)
    assert out["rows_not_zero"] == {"receivables.overdue_amount": 2}
    rows.pop()
    assert "rows_not_zero" not in query_metrics.summarize(rows, {"measures": ["receivables.overdue_amount"]}, view, None)


def test_pnl_totals_carry_margins_worked_out_in_code():
    view = CATALOG.view("pnl")
    rows = [{"pnl.currency": "AED", "pnl.revenue": "4798545.31", "pnl.gross_profit": "1251033.24",
             "pnl.net_profit": "819119.40"}]
    out = query_metrics.summarize(rows, {"measures": ["pnl.revenue", "pnl.gross_profit", "pnl.net_profit"]}, view, None)
    assert out["margins"] == {"gross_margin_pct": "26.07", "net_margin_pct": "17.07"}


def test_no_margins_without_revenue_or_for_other_views():
    view = CATALOG.view("pnl")
    rows = [{"pnl.currency": "AED", "pnl.revenue": "0", "pnl.net_profit": "-5"}]
    assert "margins" not in query_metrics.summarize(rows, {"measures": ["pnl.revenue", "pnl.net_profit"]}, view, None)
    recv = CATALOG.view("receivables")
    rows = [{"receivables.currency": "AED", "receivables.overdue_amount": "5"}]
    assert "margins" not in query_metrics.summarize(rows, {"measures": ["receivables.overdue_amount"]}, recv, None)
