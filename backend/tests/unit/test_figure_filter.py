import pytest

from gemini_brain.policy.figure_filter import is_exempt, known_numbers, mentions
from gemini_brain.policy.figure_sources import figure_sources

DATA = [{"tool": "query_metrics", "input": {"view": "receivables"}, "result": {
    "view": "receivables", "notes": ["Period: 2026"],
    "rows": [{"receivables.customer_name": "A", "receivables.outstanding": "100000.50"},
             {"receivables.customer_name": "B", "receivables.outstanding": "300000.50"}]}}]


def exempt(text, known=frozenset()):
    return [is_exempt(m, set(known)) for m in mentions(text)]


@pytest.mark.parametrize("text", [
    "VAT is charged at 5%.",
    "Corporate tax is 9% above the threshold.",
    "You must register above AED 375,000.",
    "Payment terms are 30 days from the invoice.",
    "Within 45 days of the period end.",
    "Step 15 of the process.",
    "See invoice INV-48213 for details.",
    "Invoice 48213 is overdue.",
    "Call +971 50 123 4567 today.",
    "The TRN is 100123456700003.",
    "Meeting at 10:30.",
    "\n15. First item",
])
def test_numbers_that_need_no_books_are_exempt(text):
    assert all(exempt(text)), mentions(text)


@pytest.mark.parametrize("text", [
    "Sales were AED 777,123.45 last month.",
    "Net margin was 46.2%.",
    "There are 150 overdue invoices.",
    "Collections reached 4,200,000.",
])
def test_claims_about_the_books_are_not_exempt(text):
    assert not any(exempt(text)), mentions(text)


def test_numbers_the_reader_typed_or_earlier_turns_fetched_are_exempt():
    typed = known_numbers("What if sales rise 15% to 1,200,000?", [55555.5])
    assert all(exempt("A rise to 1,200,000 gives 55,555.50.", typed))


def test_unchecked_is_marked_only_when_asked_for():
    answer = "Total 400,001.00 and a surprise 777,123.45."
    on = figure_sources(answer, DATA)
    off = figure_sources(answer, DATA, flag_unchecked=False)
    assert on["unchecked"] == 1 and {f["text"] for f in on["figures"] if f["source"].get("kind") == "unchecked"} == {"777,123.45"}
    assert off["unchecked"] == 0 and off["checked"] == 1


def test_the_question_exempts_what_the_user_typed():
    block = figure_sources("If you raise it to 777,123.45 the total is 400,001.00.", DATA,
                           question="What if it were 777,123.45?")
    assert block["unchecked"] == 0


def test_row_count_links_a_count_but_not_a_length_of_time():
    many = [{"tool": "query_metrics", "input": {"view": "sales"}, "result": {"view": "sales", "rows": [
        {"sales.customer_name": f"C{i}", "sales.total": str(1000 + i)} for i in range(30)]}}]
    block = figure_sources("30 customers bought; payment terms are 30 days.", many)
    assert block["checked"] == 1 and block["traced"] == 1
    assert block["figures"][0]["source"]["field"] == "Rows returned"
