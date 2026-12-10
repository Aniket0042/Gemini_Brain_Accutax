"""A report, PDF or Excel asked for after a file check is built from that check, not from other figures."""
from gemini_brain.agent.preview import export_rows
from gemini_brain.files import export

CHECK = {"rows": [
    {"file": "03.pdf", "verdict": "not_booked", "supplier": "Nimbus", "number": "N1", "date": "2026-12-01", "total": 2625.0, "reasons": []},
    {"file": "07.docx", "verdict": "not_a_bill", "supplier": None, "number": None, "date": None, "total": None,
     "reasons": ["This is a other, not a bill."]}]}
STATEMENT = {"matched": [{"statement": {"reference": "Invoice DL-4401", "date": "2026-11-02", "debit": 2100.0},
                          "book": {"number": "DL-4401", "total": 2000.0}, "reasons": ["amount differs"]}],
             "only_on_statement": [{"reference": "Invoice DL-4402", "date": "2026-11-05", "debit": 840.0}],
             "only_in_books": [{"number": "DL-9", "date": "2026-11-06", "total": 99.0}],
             "credits": [{"reference": "Payment", "date": "2026-11-24", "credit": 3000.0}]}


def test_a_check_becomes_one_row_per_file_with_plain_results():
    rows = export.rows_of("files_check_bills", CHECK)
    assert [r["Result"] for r in rows] == ["Not booked", "Not a bill"] and rows[0]["Total"] == 2625.0
    assert rows[1]["Why"].startswith("This is a other")


def test_a_statement_becomes_rows_for_every_list():
    rows = export.rows_of("files_reconcile_statement", STATEMENT)
    assert [r["Result"] for r in rows] == ["Matched, differs", "Only on statement", "Only in books", "Payment or credit"]
    assert rows[0]["Statement amount"] == 2100.0 and rows[0]["Books amount"] == 2000.0 and rows[3]["Statement amount"] == 3000.0


def test_other_tools_and_errors_give_no_rows():
    assert export.rows_of("query_metrics", CHECK) == [] and export.rows_of("files_check_bills", {"error": "x"}) == []


def test_the_file_result_wins_over_a_bigger_books_query_and_the_latest_one_is_used():
    books = {"tool": "query_metrics", "input": {}, "result": {"rows": [{"purchases.net": i} for i in range(500)]}}
    first = {"tool": "files_check_bills", "input": {}, "result": CHECK}
    later = {"tool": "files_reconcile_statement", "input": {}, "result": STATEMENT}
    assert len(export_rows([books, first])) == 2
    assert export_rows([books, first, later])[0]["Result"] == "Matched, differs"
    assert export_rows([books]) and "Result" not in export_rows([books])[0]
