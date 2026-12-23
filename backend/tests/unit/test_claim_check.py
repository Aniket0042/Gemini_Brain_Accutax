"""KAN-38: the 'figures verified' badge approved a ranking built from single bills (KAN-37)."""
import datetime as dt

import pytest

from gemini_brain.policy.claim_check import claim_issues, is_party_ranking

ASKED = "How much do we owe suppliers in total as of 14 December 2026, and who are the top 3 suppliers we owe?"

BILLS = {"tool": "list_documents", "input": {"type": "open_payables", "limit": 20},
         "result": {"rows": [{"document_number": "BIL-2024-ORG-6-1334", "vendor_name": "Guangzhou Lumina",
                              "outstanding": "61476.73"}]}}
TOTAL = {"tool": "query_metrics", "input": {"view": "payables", "measures": ["payables.outstanding"]},
         "result": {"totals": {"outstanding": "3473839.10"}}}
BY_SUPPLIER = {"tool": "query_metrics",
               "input": {"view": "payables", "measures": ["payables.outstanding"], "group_by": ["payables.vendor_name"]},
               "result": {"rows": [{"vendor_name": "Falcon IT Wholesale", "outstanding": "397909.97"}]}}


@pytest.mark.parametrize("question", [
    ASKED, "top 5 customers by balance", "Who are our biggest suppliers?", "who owes us the most?",
    "which customers owe us most"])
def test_party_rankings_are_recognised(question):
    assert is_party_ranking(question)


@pytest.mark.parametrize("question", [
    "How much do we owe suppliers in total?", "list overdue bills", "what is the top line of the P&L",
    "largest single bill this month", ""])
def test_other_questions_are_not_rankings(question):
    assert not is_party_ranking(question)


def test_ranking_built_from_single_bills_is_flagged():
    issues = claim_issues(ASKED, [TOTAL, BILLS])
    assert len(issues) == 1 and "individual bills" in issues[0]


def test_ranking_grouped_by_supplier_is_not_flagged():
    assert claim_issues(ASKED, [TOTAL, BY_SUPPLIER]) == []


def test_ranking_with_both_calls_is_not_flagged():
    assert claim_issues(ASKED, [BILLS, BY_SUPPLIER]) == []


def test_plain_listing_is_never_flagged():
    assert claim_issues("list overdue bills", [BILLS]) == []


def test_ranking_with_no_documents_is_not_flagged():
    assert claim_issues(ASKED, [TOTAL]) == []


# KAN-41: "current" questions were answered in 2 s from chat memory, and the cash figure flipped between sources.
@pytest.mark.parametrize("question", [
    "What is my current cash and bank balance across accounts?", "how much cash do we have right now",
    "what are our receivables today", "bank balance now", "what do we currently owe suppliers"])
def test_position_now_questions_are_recognised(question):
    from gemini_brain.policy.claim_check import is_position_now
    assert is_position_now(question)


@pytest.mark.parametrize("question", [
    "cash balance on 31 March 2025", "profit and loss for Q4", "list overdue bills", "now explain VAT", ""])
def test_historic_or_unrelated_questions_are_not_position_now(question):
    from gemini_brain.policy.claim_check import is_position_now
    assert not is_position_now(question)


def test_current_cash_answered_without_any_lookup_is_flagged():
    issues = claim_issues("What is my current cash balance?", [])
    assert len(issues) == 1 and "not looked up again" in issues[0]


def test_current_cash_with_a_fresh_lookup_is_not_flagged():
    assert claim_issues("What is my current cash balance?", [TOTAL]) == []


def test_historic_cash_without_lookup_is_not_flagged():
    assert claim_issues("cash balance on 31 March 2025", []) == []


def test_prompt_tells_the_model_to_requery_and_to_use_the_books_for_cash():
    from gemini_brain.agent import prompt
    assert "is queried again in this turn" in prompt.RULES
    assert "view balance_sheet measure cash_and_bank" in prompt.RULES
    assert "never state the feed's total (or 0)" in prompt.RULES


# KAN-38: a real figure used for the wrong claim must not be badged as verified.
def _top3():
    rows = [{"payables.vendor_name": "Falcon IT Wholesale LLC", "payables.outstanding": "397909.97"},
            {"payables.vendor_name": "Golden Harvest Foods FZE", "payables.outstanding": "388013.07"},
            {"payables.vendor_name": "Al Noor Networking Supplies LLC", "payables.outstanding": "325360.16"}]
    return {"tool": "query_metrics",
            "input": {"view": "payables", "measures": ["payables.outstanding"], "group_by": ["payables.vendor_name"],
                      "limit": 3},
            "result": {"rows": rows, "notes": ["Only the first 3 rows are returned; there may be more.",
                                              "These 3 rows are not the whole list, so their sum is not the total."]}}


def test_a_total_that_is_the_sum_of_a_top_n_list_is_flagged():
    answer = "You owe suppliers AED 1,111,283.20 in total. Top 3: Falcon 397,909.97, Golden 388,013.07, Al Noor 325,360.16"
    issues = claim_issues(ASKED, [_top3()], answer)
    assert any("only the sum of the 3 rows" in i for i in issues)


def test_the_real_total_next_to_a_top_n_list_is_not_flagged():
    answer = "You owe AED 3,525,010.65 in total. Top 3: Falcon 397,909.97, Golden 388,013.07, Al Noor 325,360.16"
    total = {"tool": "query_metrics", "input": {"view": "payables", "measures": ["payables.outstanding"]},
             "result": {"rows": [{"payables.outstanding": "3525010.65"}]}}
    assert claim_issues(ASKED, [_top3(), total], answer) == []


def test_an_uncapped_list_may_be_summed():
    entry = _top3()
    entry["result"]["notes"] = []
    assert claim_issues("what do we owe each supplier", [entry], "Together AED 1,111,283.20") == []


def _named(value):
    return {"tool": "list_documents",
            "input": {"type": "open_receivables", "filters": [
                {"member": "receivables.customer_name", "operator": "contains", "values": [value]}]},
            "result": {"rows": [{"customer_name": value}]}}


def test_a_search_for_another_customer_than_the_one_asked_is_flagged():
    issues = claim_issues("Show invoices for Zenith Polymers LLC", [_named("Zenith Contracting FZ-LLC")], "ok")
    assert any("Zenith Polymers LLC" in i and "Zenith Contracting" in i for i in issues)


@pytest.mark.parametrize("searched", ["Zenith Polymers LLC", "Zenith Polymers", "zenith polymers llc"])
def test_a_search_for_the_customer_asked_is_not_flagged(searched):
    assert claim_issues("Show invoices for Zenith Polymers LLC", [_named(searched)], "ok") == []


def test_no_company_in_the_question_means_no_name_check():
    assert claim_issues("show unpaid invoices", [_named("Zenith Contracting FZ-LLC")], "ok") == []


# Sign flip: a negative expense (net gain) written as a plain cost.
PNL = {"tool": "query_metrics", "input": {"view": "pnl"},
       "result": {"rows": [{"pnl.operating_expenses": "434565.77", "pnl.non_operating_expenses": "-2651.93",
                            "pnl.net_profit": "819119.40"}]}}


def test_a_negative_expense_shown_as_a_cost_is_flagged():
    answer = "Operating expenses were AED 434,565.77 and non-operating expenses AED 2,651.93 from FX gain."
    issues = claim_issues("p&l", [PNL], answer.replace(" from FX gain", " this year"))
    assert any("net gain of 2,651.93" in i for i in issues)


@pytest.mark.parametrize("answer", [
    "Non-operating expenses: -2,651.93.",
    "Non-operating expenses: AED -2,651.93.",
    "Non-operating expenses were (2,651.93).",
    "Non-operating expenses were a net gain of AED 2,651.93.",
    "Non-operating expenses AED 2,651.93 (a credit).",
    "Operating expenses were AED 434,565.77.",
])
def test_a_negative_expense_with_its_sign_or_gain_wording_is_not_flagged(answer):
    assert claim_issues("p&l", [PNL], answer) == []


def test_a_reason_not_in_the_data_is_flagged():
    issues = claim_issues("p&l", [PNL], "Non-operating: -2,651.93, a net gain, mainly from foreign exchange gains.")
    assert any("foreign exchange" in i for i in issues)


def test_a_reason_that_the_data_shows_is_not_flagged():
    fx = {"tool": "query_metrics", "input": {}, "result": {"rows": [{"ledger.account_name": "Foreign Exchange Gain"}]}}
    assert claim_issues("why", [PNL, fx], "Net gain of 2,651.93 from foreign exchange gain.") == []


def test_an_invented_cause_for_a_bank_gap_is_flagged():
    answer = ("The difference indicates that the books include transactions not yet cleared by the banks "
              "or timing differences.")
    issues = claim_issues("cash and bank balance", [PNL], answer)
    assert any("not yet cleared" in i or "timing difference" in i for i in issues)

# ── "Last N days" answered for another period (KAN-38 retest, 17 Dec 2026) ──────────────────────

TODAY = dt.date(2026, 12, 17)
LAST_30 = "What is my total output VAT and net VAT payable for the last 30 days?"


def _vat(period=None, note=None):
    return {"tool": "query_metrics", "input": {"view": "vat", **({"period": period} if period else {})},
            "result": {"rows": [{"output_vat": "57584.42"}], "notes": [note] if note else []}}


def test_last_30_days_answered_for_last_month_is_flagged():
    data = [_vat({"preset": "last_month"}, "Period: 2026-11-01 to 2026-11-30.")]
    issues = claim_issues(LAST_30, data, "Output VAT 57,584.42", today=TODAY)
    assert issues == ["You asked about the last 30 days (2026-11-17 to 2026-12-17), but the figures cover "
                      "2026-11-01 to 2026-11-30."]


def test_no_period_given_means_year_to_date_and_is_flagged():
    assert claim_issues(LAST_30, [_vat(None, "Period: 2026-01-01 to 2026-12-17.")], "", today=TODAY)


@pytest.mark.parametrize("period", [
    {"preset": "last_30_days"}, {"start": "2026-11-17", "end": "2026-12-17"},
    {"start": "2026-11-18", "end": "2026-12-17"}, {"start": "2026-11-17", "end": "2026-12-16"}])
def test_the_window_asked_is_not_flagged(period):
    assert claim_issues(LAST_30, [_vat(period)], "", today=TODAY) == []


def test_a_comparison_with_the_days_before_is_not_flagged():
    data = [_vat({"start": "2026-10-18", "end": "2026-11-16"}), _vat({"preset": "last_30_days"})]
    assert claim_issues("sales in the last 30 days against the 30 days before", data, "", today=TODAY) == []


@pytest.mark.parametrize("question", [
    "output VAT last month", "VAT for the last 3 months", "bills due in the next 30 days", "bills 30 days overdue"])
def test_other_periods_are_left_alone(question):
    assert claim_issues(question, [_vat({"preset": "last_month"})], "", today=TODAY) == []


def test_weeks_count_as_seven_days():
    assert claim_issues("sales in the past 2 weeks", [_vat({"preset": "last_month"})], "", today=TODAY)
    assert claim_issues("sales in the past 2 weeks", [_vat({"start": "2026-12-03", "end": "2026-12-17"})], "",
                        today=TODAY) == []


def test_current_status_views_and_mail_searches_have_no_period():
    data = [{"tool": "outlook_search_mail", "input": {"newer_than_days": 7}, "result": {"messages": []}},
            {"tool": "query_metrics", "input": {"view": "receivables"}, "result": {"notes": ["Current status."]}}]
    assert claim_issues("Which bills came in the last 7 days?", data, "", today=TODAY) == []
