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


def test_counts_checked_and_traced_and_marks_the_untraced_as_not_checked():
    block = figure_sources("Profit 94,000 and a surprise 777,777.", DATA)
    assert block["checked"] == 2
    assert block["traced"] == 1
    assert block["unchecked"] == 1
    kinds = {f["text"]: f["source"].get("kind") for f in block["figures"]}
    assert kinds == {"94,000": None, "777,777": "unchecked"}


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


from gemini_brain.agent import history
from gemini_brain.policy.figure_sources import build_index


def test_earlier_turn_figures_trace_and_say_so():
    earlier = build_index(DATA)
    block = figure_sources("As we saw before, net profit was 94,000.", [], earlier=earlier)
    fig = block["figures"][0]
    assert fig["text"] == "94,000"
    assert fig["source"]["earlier"] is True and fig["source"]["report"] == "Profit and loss"


def test_this_turn_wins_over_an_earlier_turn():
    now = [{"tool": "query_metrics", "input": {"view": "sales"}, "result": {"view": "sales", "rows": [
        {"sales.total": "94000"}], "notes": ["Period: 2026"]}}]
    block = figure_sources("Total 94,000.", now, earlier=build_index(DATA))
    assert block["figures"][0]["source"]["report"] == "Sales"
    assert "earlier" not in block["figures"][0]["source"]


def test_evidence_is_saved_per_turn_and_only_the_last_few_kept():
    state = {}
    for _ in range(history.EVIDENCE_TURNS + 2):
        state = history.add_evidence(state, DATA)
    assert len(state[history.EVIDENCE_KEY]) == history.EVIDENCE_TURNS
    assert history.earlier_evidence(state)[0]["field"] == "Net profit"
    assert history.earlier_evidence({}) == []


def test_fix_sums_leaves_a_figure_before_a_complete_equation_alone():
    from gemini_brain.policy.verifier import fix_sums
    text = "plus the overdue receivables of 3,344,208.47 (3,447,097.67 + 3,344,208.47 = 6,791,306.14)."
    assert fix_sums(text) == (text, [])
    # a real wrong sum is still corrected
    fixed, fixes = fix_sums("AED 7,059.00 (3,549.00 + 1,953.00 + 1,921.50)")
    assert "7,423.50" in fixed and fixes


def test_tile_values_are_traced_when_added_after_the_answer():
    tiles = "AED 94,000\n10.5%"
    block = figure_sources("Short answer.\n\n" + tiles, DATA)
    assert [f["text"] for f in block["figures"]][0] == "94,000"


SUPPLIERS = [{
    "tool": "query_metrics",
    "input": {"view": "payables"},
    "result": {
        "view": "payables",
        "rows": [
            {"payables.vendor_name": "Falcon IT", "payables.overdue_amount": "308807.55"},
            {"payables.vendor_name": "Al Safa", "payables.overdue_amount": "255036.25"},
            {"payables.vendor_name": "Hamdan Forklift", "payables.overdue_amount": "0"},
        ],
        "rows_not_zero": {"payables.overdue_amount": 2},
    },
}]


def test_a_count_of_rows_above_zero_is_traced():
    block = figure_sources("2 suppliers have overdue bills, led by Falcon IT (308,807.55).", SUPPLIERS)
    assert block["unchecked"] == 0


def test_badge_counts_a_not_checked_figure_as_unverified():
    from gemini_brain.policy.figure_sources import badge_agrees
    verification = {"grounded": True, "checked": 3, "matched": 3, "unmatched": []}
    traced = {"unchecked": 1, "figures": [{"text": "34", "value": 34.0, "source": {"kind": "unchecked"}},
                                          {"text": "260", "value": 260.0, "source": {"report": "x"}}]}
    out = badge_agrees(verification, traced)
    assert out["grounded"] is False and out["unmatched"] == ["34"] and out["matched"] == 2
    assert verification["grounded"] is True  # the turn's own record is left alone


def test_badge_is_unchanged_when_the_footer_has_nothing_unchecked():
    from gemini_brain.policy.figure_sources import badge_agrees
    verification = {"grounded": True, "checked": 3, "matched": 3, "unmatched": []}
    assert badge_agrees(verification, {"unchecked": 0, "figures": []}) is verification
    assert badge_agrees(verification, None) is verification
