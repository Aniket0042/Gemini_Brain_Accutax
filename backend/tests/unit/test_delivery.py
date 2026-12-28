"""Phrase-matrix tests for delivery detection."""
from gemini_brain.artifacts.delivery import detect_delivery


def test_bar_chart_phrase():
    d = detect_delivery("show as a bar chart")
    assert d.mode == "chart"
    assert d.chart_hint == "bar"
    assert not d.wants_file


def test_graph_revenue():
    d = detect_delivery("graph revenue this year")
    assert d.mode == "chart"
    assert d.wants_chart


def test_export_pnl_excel():
    d = detect_delivery("export P&L to excel")
    assert d.mode == "file"
    assert d.format == "xlsx"


def test_send_me_a_pdf():
    d = detect_delivery("send me a pdf")
    assert d.mode == "file"
    assert d.format == "pdf"


def test_csv_of_overdue():
    d = detect_delivery("csv of overdue invoices")
    assert d.mode == "file"
    assert d.format == "csv"


def test_generic_export_defaults_xlsx():
    d = detect_delivery("download this report")
    assert d.mode == "file"
    assert d.format == "xlsx"


def test_pdf_with_chart_is_both():
    d = detect_delivery("export this as a PDF with a chart")
    assert d.mode == "both"
    assert d.format == "pdf"
    assert d.wants_chart


def test_powerpoint():
    d = detect_delivery("make a powerpoint of the P&L")
    assert d.format == "pptx"
    assert d.wants_file


def test_word_doc():
    d = detect_delivery("give me a word document of this")
    assert d.format == "docx"


def test_chart_of_accounts_is_not_a_graph():
    d = detect_delivery("show the chart of accounts")
    assert d.mode == "none"


def test_chart_of_accounts_plus_pdf():
    d = detect_delivery("export chart of accounts as pdf")
    assert d.mode == "file"
    assert d.format == "pdf"
    assert not d.wants_chart


def test_plain_data_query_is_none():
    d = detect_delivery("what is total income this year?")
    assert d.mode == "none"


def test_pnl_with_trend_opens_chart():
    d = detect_delivery(
        "Generate a detailed profit & loss report for this quarter with trend analysis and key insights."
    )
    assert d.mode == "chart"
    assert d.wants_chart


def test_plain_pnl_statement_is_not_a_graph():
    d = detect_delivery(
        "Generate our profit and loss statement for this fiscal year, broken down by month, "
        "including revenue, cost of sales, operating expenses, and net profit."
    )
    assert d.mode == "none"
    assert not d.wants_chart


def test_explicit_graph_on_pnl_is_a_chart():
    d = detect_delivery("profit and loss with a monthly revenue vs expenses graph")
    assert d.wants_chart


def test_visualize():
    d = detect_delivery("visualize monthly expenses")
    assert d.mode == "chart"


def test_pie_hint():
    d = detect_delivery("pie chart of expenses by category")
    assert d.chart_hint == "pie"


def test_trend_sets_line_hint():
    d = detect_delivery("Plot monthly income trend for this year")
    assert d.mode == "chart"
    assert d.chart_hint == "line"
    assert d.wants_chart


def test_line_graph_hint():
    d = detect_delivery("give me a line graph of revenue")
    assert d.chart_hint == "line"


def test_donut_chart_hint():
    d = detect_delivery("donut chart of expenses")
    assert d.chart_hint == "donut"


def test_send_as_markdown():
    d = detect_delivery("send this as markdown")
    assert d.mode == "file"
    assert d.format == "md"


def test_export_dot_md():
    d = detect_delivery("export the P&L as .md")
    assert d.mode == "file"
    assert d.format == "md"



def test_chart_without_the_word_chart():
    # Real EC2 question: "graphical representation" got no chart and the model said it cannot draw one.
    for q in (
        "i want this graphical representation",
        "show this graphically",
        "visual representation please",
        "show it visually",
        "make a diagram of this",
        "an infographic of sales",
        "draw this",
        "can you draw the receivables",
        "illustrate this",
        "sketch it",
        "show it as bars",
        "pictorial view",
        "show me a picture of this",
        "as an image",
        "histogram of invoices",
        "heatmap of sales by month",
        "scatter of customers",
        "make a dashboard",
        "chartify this",
        "graphic please",
        "grpah this",
        "barchart",
        "piechart",
        "linegraph",
        "رسم بياني للمبيعات",
        "مخطط",
    ):
        assert detect_delivery(q).wants_chart, q


def test_not_a_chart():
    for q in (
        "show the chart of accounts",
        "visual check of invoices",
        "draw up an invoice for Acme",
        "draw up a quote",
        "go back to the dashboard",
        "show me the image of invoice INV-12",
        "list the visual merchandising expenses",
        "create an invoice for 5 hours",
    ):
        assert not detect_delivery(q).wants_chart, q


def test_file_names_and_store_talk_are_not_file_requests():
    from gemini_brain.artifacts.delivery import detect_delivery
    for q in ("okay read README.md and summarize this to me",
              "open functional requirements folder in my gdrive and list all the docs",
              "find the Falcon invoice pdf in my Drive",
              "read invoice.pdf from sharepoint"):
        assert detect_delivery(q).mode == "none", q
    # a real export still works, also next to a store word
    assert detect_delivery("export the P&L as pdf").format == "pdf"
    assert detect_delivery("download the invoices in my drive as excel").format == "xlsx"


def test_saving_an_existing_file_to_a_store_is_not_a_request_to_make_one():
    for q in ("Save that PDF to my Google Drive.", "save it to my SharePoint folder Finance Reports",
              "Please upload the report to OneDrive", "Save the same report to my Drive"):
        assert detect_delivery(q).mode == "none", q
    # making a new file and saving it still builds the file
    assert detect_delivery("Make a PDF of the VAT summary and save it to my Google Drive").mode == "file"
    assert detect_delivery("Export the VAT summary as PDF").mode == "file"


def test_fetching_files_the_person_already_has_makes_no_new_file():
    for q in ("Download all the invoices in my Google Drive as a zip", "zip the PDFs in my SharePoint",
              "download the contracts from our shared drive", "Download the PDF invoices from my Gmail",
              "send me the statements in my inbox"):
        assert detect_delivery(q).mode == "none", q
    for q in ("Download the bills in my Gmail as excel", "export the invoices in my drive to csv"):
        assert detect_delivery(q).mode == "file", q
    assert detect_delivery("Download the overdue invoices").format == "xlsx"
    assert detect_delivery("send me the P&L in an email").mode != "none"


def test_a_fetch_from_a_store_does_not_inherit_the_last_answers_file():
    from gemini_brain.artifacts.delivery import carry_delivery
    previous = {"mode": "chart", "format": None, "chart_hint": "line"}
    assert carry_delivery("now download the invoices in my Google Drive", previous).mode == "none"
    assert carry_delivery("now add net profit to it", previous).mode == "chart"
