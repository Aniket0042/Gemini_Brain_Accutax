"""The badge on an answer that shows a journal entry: its number and its own total are not "unverified"."""
import pytest

from gemini_brain.policy.figure_filter import mentions
from gemini_brain.policy.figure_sources import badge_agrees, figure_sources
from gemini_brain.policy.verifier import verify_answer

ROWS = [{"journal_id": "77", "journal_number": "JE-9-2026-00000451", "account_name": name, "debit": d, "credit": c}
        for name, d, c in (("Accounts Receivable", "1500.40", "0"), ("Cost of Goods Sold", "900.25", "0"),
                           ("Inventory", "0", "900.25"), ("Sales", "0", "1500.40"))]
ANSWER = ("**[JE-9-2026-00000451](https://books.test/journal-entries/77)** on 3 July 2026: receivables 1,500.40, cost of "
          "goods sold 900.25. Total **2,400.65**.")


def _result(rows, notes=()):
    return {"type": "journal_lines", "rows": rows, "row_count": len(rows), "notes": list(notes)}


def _badge(answer, result):
    report = verify_answer(answer, [result]).to_public()
    data = [{"tool": "list_documents", "input": {}, "result": result}]
    return badge_agrees(report, figure_sources(answer, data))["unmatched"]


def test_a_right_answer_about_an_entry_is_verified():
    assert _badge(ANSWER, _result(ROWS)) == []


def test_a_wrong_total_or_a_made_up_number_is_still_flagged():
    assert "2,900.65" in _badge(ANSWER.replace("2,400.65", "2,900.65"), _result(ROWS))
    assert "00000999" in _badge(ANSWER.replace("00000451", "00000999"), _result(ROWS))


@pytest.mark.parametrize("result", [
    _result(ROWS[:3]),                                                # debits and credits differ: lines are missing
    _result(ROWS, ["Only the first 4 documents are listed; there may be more."])])      # the result was cut at its limit
def test_a_partial_entry_vouches_for_no_total(result):
    assert verify_answer("Total 2,400.65", [result]).unmatched == ["2,400.65"]


def test_lines_of_different_entries_are_not_added_together():
    other = [{**r, "journal_id": "78", "debit": "70" if r["debit"] != "0" else "0",
              "credit": "70" if r["credit"] != "0" else "0"} for r in ROWS]
    assert verify_answer("Total 2,540.65", [_result(ROWS + other)]).unmatched == ["2,540.65"]


@pytest.mark.parametrize("text,figures", [
    ("Entry JE-9-2026-00000451 holds 1,500.40", ["1,500.40"]),
    ("[INV-2026-ORG-9-0713](https://books.test/income/details/9912) for 640.00", ["640.00"]),
    ("Net-of-VAT-1,250.00 stays a figure", ["1,250.00"])])
def test_document_numbers_and_link_addresses_are_not_figures(text, figures):
    assert [m["text"] for m in mentions(text)] == figures


def test_account_codes_from_the_data_are_not_flagged_and_others_are():
    rows = [{**r, "account_code": code} for r, code in zip(ROWS, ("1100", "5000", "1200", "4020"))]
    answer = "| Accounts Receivable (1100) | 1,500.40 |\n| Cost of Goods Sold (5000) | 900.25 |\n| Other (7777) | 0.00 |"
    assert _badge(answer, _result(rows)) == ["7777"]
