from gemini_brain.policy.figure_formulas import find_formula
from gemini_brain.policy.figure_sources import build_index, figure_sources

CASH = [{"tool": "cash_forecast", "input": {}, "result": {
    "opening_cash": "3408829.31", "closing_cash": "3447097.67",
    "overdue_receivables": "3344208.47", "overdue_payables": "1116304.03", "notes": ["Period: 2026"]}}]
AGED = [{"tool": "query_metrics", "input": {"view": "receivables"}, "result": {
    "view": "receivables", "notes": ["Period: 2026"],
    "rows": [{"receivables.customer_name": "A", "receivables.outstanding": "1000.50"},
             {"receivables.customer_name": "B", "receivables.outstanding": "3000.50"}]}}]


def test_difference_is_found_to_the_shown_precision():
    found = find_formula("38,268", 38268.0, build_index(CASH))
    assert found["formula"] == "Closing cash − Opening cash"
    assert round(found["result"], 2) == 38268.36


def test_three_terms_are_found():
    found = find_formula("5,675,002.11", 5675002.11, build_index(CASH))
    assert [p["sign"] for p in found["parts"]] == ["+", "+", "−"]


def test_column_total_and_share():
    index = build_index(AGED)
    assert find_formula("4,001.00", 4001.0, index)["formula"].startswith("Total of outstanding")
    share = find_formula("25%", 25.0, index)
    assert share["formula"].endswith("÷ total of outstanding × 100")


def test_no_formula_means_no_claim():
    assert find_formula("777,123.45", 777123.45, build_index(CASH)) is None
    # a small whole number or a whole percent outside a column is never searched
    assert find_formula("37", 37.0, build_index(CASH)) is None
    assert find_formula("56%", 56.0, build_index(CASH)) is None
    assert find_formula("1.2m", 1_200_000.0, build_index(CASH)) is None


def test_block_marks_calculated_and_counts_them():
    block = figure_sources("Cash rose by 38,268 to 3,447,097.67.", CASH)
    kinds = {f["text"]: f["source"].get("kind") for f in block["figures"]}
    assert kinds == {"38,268": "calculated", "3,447,097.67": None}
    assert block["traced"] == 2 and block["calculated"] == 1


def test_formula_may_use_an_earlier_turn():
    block = figure_sources("Cash rose by 38,268.", [], earlier=build_index(CASH))
    assert block["figures"][0]["source"]["kind"] == "calculated"
    assert block["figures"][0]["source"]["earlier"] is True
