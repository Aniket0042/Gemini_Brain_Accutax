"""Detect whether the user asked for a chart, a downloadable file, or both.

Orthogonal to the 7-type data intent classifier: routing still picks the
data source; this only decides how the retrieved payload is presented.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional

FILE_PDF = re.compile(r"\b(pdf|as a pdf)\b", re.IGNORECASE)
FILE_DOCX = re.compile(
    r"\b(docx|word\s+doc(?:ument)?|(?:^|\s)docs?(?:\s|$)|as a word)\b",
    re.IGNORECASE,
)
FILE_PPTX = re.compile(
    r"\b(pptx?|powerpoint|slides?|presentation)\b",
    re.IGNORECASE,
)
FILE_XLSX = re.compile(
    r"\b(xlsx|xls\b|excel|spreadsheet|workbook)\b",
    re.IGNORECASE,
)
FILE_CSV = re.compile(r"\bcsv\b", re.IGNORECASE)
FILE_MD = re.compile(r"\bmarkdown\b|\.md\b", re.IGNORECASE)
EXPORT_GENERIC = re.compile(
    r"\b(export|download|send me|give me (?:a |the )?file|as a file)\b",
    re.IGNORECASE,
)

#: "README.md", "invoice.pdf": a name, not a format request.
FILE_NAME = re.compile(r"[\w\-]+\.(?:md|pdf|docx?|xlsx?|csv|pptx?|txt)\b", re.IGNORECASE)
#: Files that live in a connected store (Drive, SharePoint, OneDrive) or a folder.
STORE_WORDS = re.compile(r"\b(?:g\s?drive|google\s+drive|drive|sharepoint|share\s?point|onedrive|one\s+drive|folders?)\b", re.IGNORECASE)
#: Wording that asks for a NEW file to be made.
MAKE_FILE = re.compile(
    r"\b(?:export|download|convert|save|generate|create|make|send me|give me|as an?\s+(?:pdf|word|excel|csv|file)|"
    r"as (?:pdf|docx|xlsx|csv)|in (?:pdf|docx|xlsx|csv) format)\b",
    re.IGNORECASE,
)
#: "Save that PDF to my Google Drive": the file already exists, so nothing new is made (files_save_report saves it).
SAVE_EXISTING = re.compile(
    r"^\W*(?:please\s+|now\s+|can you\s+|could you\s+)?(?:save|upload|put|store|copy|move)\s+"
    r"(?:that|it|this|the\s+(?:same\s+|above\s+|last\s+)?(?:pdf|file|report|excel|xlsx|csv|document))\b[^.?!]*\b"
    r"(?:g\s?drive|google\s+drive|drive|sharepoint|share\s?point|onedrive|one\s+drive|folders?)\b",
    re.IGNORECASE,
)
FILE_FORMAT_WORDS = re.compile(
    r"\b(?:pdf|docx|csv|xlsx?|pptx?|markdown|word\s+doc(?:ument)?|(?:^|\s)docs?(?:\s|$)|slides?|presentation|spreadsheet|workbook)\b",
    re.IGNORECASE,
)

#: "Download the invoices in my Google Drive as a zip", "export the PDFs from my Gmail": files the person already
#: has somewhere else. No new file of figures is wanted.
FETCH_STORED = re.compile(
    r"\b(?:download|export|zip|send me|give me)\b[^.?!]*\b(?:in|on|from|inside|within)\s+"
    r"(?:(?:my|our|the|this|that|your)\s+)?(?:shared\s+|team\s+|work\s+)?"
    r"(?:g\s?drive|google\s+drive|drive|sharepoint|share\s?point|onedrive|one\s+drive|folders?|"
    r"gmail|outlook|inbox|mailbox|e-?mails?)\b",
    re.IGNORECASE,
)
#: "... as excel", "to PDF", "in csv format": a new file in a named format is wanted after all.
INTO_FORMAT = re.compile(
    r"\b(?:as|to|into|in)\s+(?:an?\s+)?(?:pdf|word|docx|excel|xlsx?|csv|spreadsheet|workbook|powerpoint|pptx?|markdown)\b",
    re.IGNORECASE,
)


def fetches_stored_files(text: str) -> bool:
    """Whether the text asks for files that already exist in a connected store or mailbox, as they are."""
    text = text or ""
    return bool(FETCH_STORED.search(text)) and not INTO_FORMAT.search(text) and not CHART_WORDS.search(text)


CHART_OF_ACCOUNTS =re.compile(r"\bchart of accounts\b", re.IGNORECASE)
CHART_WORDS = re.compile(
    r"\b(charts?|graphs?|plotted|plots?|visuali[sz]e|visuali[sz]ation|"
    # "graphical representation", "show it visually", "a diagram of this": no chart word, still a chart
    r"graphical(?:ly)?|graphics?|grpahs?|visually|visuals|diagrams?|infographics?|pictorial|"
    # "visual" alone is too loose ("visual check of invoices"): only with a presentation noun
    r"visual\s+(?:representation|view|form|format|summary|breakdown|overview|comparison|display)|"
    r"histograms?|heat\s?maps?|scatter(?:\s?plots?)?|chartify|"
    r"barcharts?|piecharts?|linecharts?|bargraphs?|linegraphs?|"
    # verbs on the data: "draw this", "draw the receivables", but not "draw up an invoice"
    r"(?:draw|sketch|illustrate)\s+(?:me\s+)?(?:it|this|that|them|these|those|the\s+\w+|my\s+\w+|our\s+\w+)|"
    r"(?:as|in)\s+(?:an?\s+)?(?:picture|image)|pictures?\s+of\s+(?:it|this|that|these|those|the|my|our)|"
    r"as\s+bars|"
    r"(?:make|build|create|show|give)\s+(?:me\s+)?(?:an?\s+|the\s+)?dashboard|"
    # Arabic: "رسم بياني" / "رسوم بيانية" (chart), "مخطط" (diagram)
    r"رسم\s*بياني|رسوم\s*بيانية|مخطط(?:ات)?|"
    r"bar charts?|pie charts?|line charts?|area charts?|pie|donut|doughnut|waterfall|"
    r"(?:stacked|horizontal)(?:\s+(?:bar|column))?|"
    r"(?:profit|p&l|pnl|cash)\s+bridge|bridge\s+(?:chart|graph)|trend(?:line)?s?|"
    # "the joined bar", "grouped columns", "bar graph", "show me a bar": bars without the word chart
    r"(?:grouped|joined|clustered|combined|side[- ]by[- ]side)\s+(?:bars?|columns?)|"
    r"(?:bars?|columns?)\s+(?:graphs?|diagrams?|charts?)|"
    r"(?:show|draw|plot|give|display)\s+(?:me\s+)?(?:an?\s+|the\s+)?(?:\w+\s+)?bars?)\b",
    re.IGNORECASE,
)
BAR_HINT = re.compile(r"\b(?:bars?|columns?)(?:\s+(?:charts?|graphs?|plots?))?\b", re.IGNORECASE)
LINE_HINT = re.compile(r"\b(?:line(?:\s+(?:chart|graph|plot))?|trend(?:line)?s?|trending)\b", re.IGNORECASE)
AREA_HINT = re.compile(r"\barea(?:\s+(?:chart|graph|plot))?\b", re.IGNORECASE)
PIE_HINT = re.compile(r"\bpie(?:\s+(?:chart|graph|plot))?\b", re.IGNORECASE)
DONUT_HINT = re.compile(r"\b(?:donut|doughnut)(?:\s+(?:chart|graph|plot))?\b", re.IGNORECASE)
WATERFALL_HINT = re.compile(
    r"\bwaterfall\b|\b(?:profit|p&l|pnl|cash)\s+bridge\b|\bbridge\s+(?:chart|graph)\b", re.IGNORECASE
)
STACKED_HINT = re.compile(r"\bstacked\b", re.IGNORECASE)
HBAR_HINT = re.compile(r"\bhorizontal(?:\s+(?:bar|column))?\b", re.IGNORECASE)

FILE_PRIORITY = (
    ("csv", FILE_CSV),
    ("xlsx", FILE_XLSX),
    ("pptx", FILE_PPTX),
    ("pdf", FILE_PDF),
    ("docx", FILE_DOCX),
    ("md", FILE_MD),
)


@dataclass(frozen=True)
class Delivery:
    """Presentation request parsed from the user query."""

    mode: str  # none | chart | file | both
    format: Optional[str] = None  # pdf | docx | pptx | xlsx | csv
    chart_hint: Optional[str] = None  # bar | hbar | stacked_bar | line | area | pie | donut | waterfall

    @property
    def wants_chart(self) -> bool:
        return self.mode in ("chart", "both")

    @property
    def wants_file(self) -> bool:
        return self.mode in ("file", "both")


def _chart_hint(text: str) -> Optional[str]:
    if DONUT_HINT.search(text):
        return "donut"
    if PIE_HINT.search(text):
        return "pie"
    if WATERFALL_HINT.search(text):
        return "waterfall"
    if STACKED_HINT.search(text):
        return "stacked_bar"
    if HBAR_HINT.search(text):
        return "hbar"
    if BAR_HINT.search(text):
        return "bar"
    if AREA_HINT.search(text):
        return "area"
    if LINE_HINT.search(text):
        return "line"
    return None


def named_formats(text: str) -> list:
    """Every file format the text names, in FILE_PRIORITY order ("as PDF and Excel" -> ["xlsx", "pdf"])."""
    return [name for name, pattern in FILE_PRIORITY if pattern.search(text or "")]


def _file_format(text: str) -> Optional[str]:
    for name, pattern in FILE_PRIORITY:
        if pattern.search(text):
            return name
    if EXPORT_GENERIC.search(text):
        return "xlsx"
    return None


def detect_delivery(query: str) -> Delivery:
    """Return the delivery mode for `query`. Fast, no LLM."""
    raw = (query or "").strip()
    if not raw:
        return Delivery(mode="none")
    # A file NAME ("read README.md") or a talk about files in a connected store ("list the docs in my drive")
    # is not a request to make a file. Only an explicit export wording keeps a file request there.
    if SAVE_EXISTING.search(raw) or fetches_stored_files(raw):
        return Delivery(mode="none")
    raw = FILE_NAME.sub(" ", raw)
    if STORE_WORDS.search(raw) and not MAKE_FILE.search(raw):
        raw = FILE_FORMAT_WORDS.sub(" ", raw)

    # "chart of accounts" is an accounting report, not a visualisation.
    stripped = CHART_OF_ACCOUNTS.sub(" ", raw)
    file_fmt = _file_format(raw)
    wants_chart = bool(CHART_WORDS.search(stripped))
    hint = _chart_hint(stripped) if wants_chart else None

    wants_report = _wants_financial_report(stripped)

    # A P&L/balance-sheet *file* export can still include a chart in the
    # artifact. A plain "show me the P&L statement" is not a graph request —
    # treating it as one made the model invent a "User: can you provide the
    # graph?" follow-up and render a chart nobody asked for.
    if file_fmt and (wants_chart or wants_report):
        # No named form: leave the hint empty so the report picks the form from
        # the data (report_spec._auto_type) instead of a blanket "bar".
        return Delivery(mode="both", format=file_fmt, chart_hint=hint)
    if file_fmt:
        return Delivery(mode="file", format=file_fmt, chart_hint=hint)
    if wants_chart:
        return Delivery(mode="chart", chart_hint=hint)
    return Delivery(mode="none")


#: A follow-up that reshapes the previous answer ("add net profit to it", "same for last year",
#: "now by quarter"), as opposed to a new standalone question.
FOLLOW_UP = re.compile(
    r"^\s*(?:and|now|also|same|then|but|just|only|instead|make it|what about|how about|add|remove|drop|include|"
    r"exclude|redo|split|break it|show it|change)\b"
    r"|\b(?:to it|to that|from it|the same|same (?:for|but|as|thing)|instead)\b",
    re.IGNORECASE,
)
FOLLOW_UP_MAX_WORDS = 14


def carry_delivery(query: str, previous: Optional[dict]) -> Delivery:
    """The delivery for `query` in a thread: its own, or the previous turn's chart or file when `query`
    is a short follow-up that reshapes that answer and names no delivery itself."""
    own = detect_delivery(query)
    if own.mode != "none" or not previous or previous.get("mode") in (None, "none"):
        return own
    if fetches_stored_files(query):  # "now download the ones in my drive" is not about the last answer's file
        return own
    words = len((query or "").split())
    if words > FOLLOW_UP_MAX_WORDS or not FOLLOW_UP.search(query or ""):
        return own
    return Delivery(mode=previous["mode"], format=previous.get("format"), chart_hint=previous.get("chart_hint"))


def as_state(delivery: Delivery) -> dict:
    """The delivery as saved in conversation_state for the next turn."""
    return {"mode": delivery.mode, "format": delivery.format, "chart_hint": delivery.chart_hint}


def _wants_financial_report(text: str) -> bool:
    has_report = bool(re.search(r"\b(reports?|statements?)\b", text, re.IGNORECASE))
    has_fin = bool(re.search(
        r"\b(profit\s*(?:and|&)\s*loss|p\s*&\s*l|p&l|income statement|"
        r"balance sheet|cash[- ]flow)\b",
        text,
        re.IGNORECASE,
    ))
    return has_report and has_fin
