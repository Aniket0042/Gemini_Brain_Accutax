from gemini_brain.policy.figure_sources import figure_sources

DATA = [{
    "tool": "query_metrics",
    "input": {"view": "pnl"},
    "result": {
        "view": "pnl",
        "rows": [
            {"pnl.organization_name": "Acme Trading LLC", "pnl.net_profit": "94000.00", "pnl.net_margin_pct": "45.2",
             "pnl.organization_id": 4521},
        ],
        "totals": {"currency": "AED", "pnl.net_profit": "94000"},
        "data_as_of": "2026-12-01T08:30:00",
        "notes": ["Period: 1 Jan 2026 to 30 Nov 2026"],
    },
}]


def test_traces_a_figure_to_its_report_line_and_period():
    block = figure_sources("Acme made a net profit of AED 94,000 this year.", DATA)
    assert block["type"] == "figure_sources"
    fig = block["figures"][0]
    assert fig["text"] == "94,000"
    src = fig["source"]
    assert src["report"] == "Profit and loss"
    assert src["field"] == "Net profit"
    assert src["row"] == "Acme Trading LLC"
    assert "2026" in src["period"]
    assert src["data_as_of"].startswith("2026-12-01")


def test_counts_checked_and_traced_and_skips_untraced():
    block = figure_sources("Profit 94,000 and a surprise 777,777.", DATA)
    assert block["checked"] == 2
    assert block["traced"] == 1
    assert [f["text"] for f in block["figures"]] == ["94,000"]


def test_ids_are_not_sources():
    assert figure_sources("Record 4521 was updated.", DATA) is None


def test_no_figures_or_no_data_gives_none():
    assert figure_sources("Nothing to report.", DATA) is None
    assert figure_sources("Profit 94,000", []) is None
    assert figure_sources("Profit 94,000", [{"tool": "x", "result": "text"}]) is None


def test_figure_with_trailing_comma_still_traces():
    block = figure_sources("Profit was 94,000, up on last year.", DATA)
    assert block and block["figures"][0]["text"] == "94,000"


def test_duplicates_listed_once_and_capped():
    block = figure_sources("94,000 then 94,000 again", DATA)
    assert len(block["figures"]) == 1


def test_a_figure_before_a_comma_is_traced():
    block = figure_sources("Revenue of AED 94,000, giving a margin of 45.2%.", DATA)
    texts = [f["text"] for f in block["figures"]]
    assert "94,000" in texts and block["checked"] == 2


def test_currency_note_is_not_a_period_and_weeks_are_not_figures():
    data = [{"tool": "cash_forecast", "input": {}, "result": {
        "weeks": 12, "closing_cash": "3447097.67",
        "notes": ["Figures are per organization, in that organization's currency."]}}]
    block = figure_sources("Closing cash is 3,447,097.67 over 12 weeks.", data)
    fig = block["figures"][0]
    assert fig["source"].get("period") is None
    assert [f["text"] for f in block["figures"]] == ["3,447,097.67"]


def test_dash_dates_are_not_figures_and_a_loss_matches_without_its_minus():
    data = [{"tool": "cash_forecast", "input": {}, "result": {"net": "-404365.78"}}]
    block = figure_sources("Week ending 27-Dec-26: net 404,365.78", data)
    assert block["checked"] == 1 and block["traced"] == 1


def test_range_ends_are_not_figures():
    block = figure_sources("The 31–60 days bucket holds 94,000; 1-30 days is empty.", DATA)
    assert block["checked"] == 1 and [f["text"] for f in block["figures"]] == ["94,000"]


def test_period_lengths_are_not_figures():
    block = figure_sources("A 90-day view; week 13 closes at 94,000 over the 13-week horizon.", DATA)
    assert block["checked"] == 1
