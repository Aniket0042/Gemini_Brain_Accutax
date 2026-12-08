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


SCENARIO = [{"tool": "cash_forecast", "input": {}, "result": {
    "opening_cash": "3408829.31", "closing_cash": "3447097.67", "overdue_receivables": "3344208.47",
    "overdue_payables": "1116304.03", "closing_cash_if_overdue_settled": "5675002.11",
    "weeks": [{"week_ending": "2026-12-13", "net": "221126.56"}, {"week_ending": "2026-12-20", "net": "-404365.78"},
              {"week_ending": "2026-12-27", "net": "121701.93"}, {"week_ending": "2027-01-03", "net": "58191.59"},
              {"week_ending": "2027-01-10", "net": "-2884.94"}, {"week_ending": "2027-01-17", "net": "44499.00"},
              {"week_ending": "2027-01-24", "net": "0"}],
    "notes": ["Period: 2026"]}}]


def test_the_working_the_answer_shows_wins():
    answer = "3,447,097.67 + 3,344,208.47 = AED 6,791,306.14"
    block = figure_sources(answer, SCENARIO)
    src = [f for f in block["figures"] if f["text"] == "6,791,306.14"][0]["source"]
    assert {p["label"].split(" · ")[0] for p in src["parts"]} == {"Closing cash", "Overdue receivables"}


def test_net_change_prefers_closing_minus_opening_when_the_answer_shows_it():
    block = figure_sources("3,447,097.67 − 3,408,829.31 = 38,268.36", SCENARIO)
    src = [f for f in block["figures"] if f["text"] == "38,268.36"][0]["source"]
    assert src["formula"] == "Closing cash − Opening cash"


def test_rows_are_named_by_their_week_and_long_totals_are_capped():
    weeks_only = [{"tool": "cash_forecast", "input": {}, "result": {
        "weeks": SCENARIO[0]["result"]["weeks"], "notes": ["Period: 2026"]}}]
    block = figure_sources("The weekly nets add up to 38,268.36.", weeks_only)
    src = block["figures"][0]["source"]
    assert src["formula"].startswith("Total of net over 7 rows")
    assert src["parts"][0]["label"] == "Net · 2026-12-13"
    assert len(src["parts"]) == 6 and src["more"] == 1


TOP5 = [{"tool": "query_metrics", "input": {"view": "receivables"}, "result": {
    "view": "receivables", "notes": ["Current status on 2026-12-08."],
    "rows": [{"receivables.customer_name": n, "receivables.outstanding": v} for n, v in [
        ("Al Wasl", "510431.89"), ("Delta", "467500.22"), ("Oasis", "198146.97"), ("Gulf", "176894.55"),
        ("Al Khayal", "157129.25"), ("Others", "2561214.82")]],
    "totals": {"currency": "AED", "receivables.outstanding": "4071317.70"}}}]
ANSWER = ("Sum: 510,431.89 + 467,500.22 + 198,146.97 + 176,894.55 + 157,129.25 = AED 1,510,102.88\n"
          "Total receivables outstanding: AED 4,071,317.70\n"
          "Share: 1,510,102.88 ÷ 4,071,317.70 = 37.1% of total outstanding receivables.")


def test_the_answers_own_sum_and_share_are_worked_out_not_unchecked():
    block = figure_sources(ANSWER, TOP5)
    kinds = {f["text"]: f["source"].get("kind") for f in block["figures"]}
    assert kinds["1,510,102.88"] == "calculated" and kinds["37.1%"] == "calculated"
    assert block["unchecked"] == 0
    total = [f for f in block["figures"] if f["text"] == "1,510,102.88"][0]["source"]
    assert total["formula"] == "Sum of 5 figures" and len(total["parts"]) == 5
    share = [f for f in block["figures"] if f["text"] == "37.1%"][0]["source"]
    assert share["formula"].endswith("÷ Total · Outstanding".replace("Total · ", "Total ")) or "÷" in share["formula"]


def test_a_wrong_sum_stays_not_checked():
    block = figure_sources("510,431.89 + 467,500.22 = 999,999.99", TOP5)
    kinds = {f["text"]: f["source"].get("kind") for f in block["figures"]}
    assert kinds["999,999.99"] == "unchecked"


def test_a_sum_with_an_untraced_term_stays_not_checked():
    block = figure_sources("510,431.89 + 123,456.78 = 633,888.67", TOP5)
    assert {f["text"]: f["source"].get("kind") for f in block["figures"]}["633,888.67"] == "unchecked"


def test_the_older_check_accepts_the_result_of_arithmetic_that_adds_up():
    from gemini_brain.policy.verifier import verify_answer
    payload = [{"rows": [510431.89, 467500.22, 198146.97, 176894.55, 157129.25], "total": 4071317.70}]
    good = "Total of top 5: 510,431.89 + 467,500.22 + 198,146.97 + 176,894.55 + 157,129.25 = AED 1,510,102.88"
    assert verify_answer(good, payload).unmatched == []
    bad = "Total of top 5: 510,431.89 + 467,500.22 = AED 1,510,102.88"
    assert "1,510,102.88" in verify_answer(bad, payload).unmatched
