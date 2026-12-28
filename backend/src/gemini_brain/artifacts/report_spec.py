"""Normalize any retrieved payload into one ReportSpec for canvas + files."""
from __future__ import annotations

from datetime import datetime, timezone
import re
from typing import Any, Dict, List, Optional, Sequence

from gemini_brain.artifacts import theme
from gemini_brain.artifacts.insights import KPI_CHART_TITLE
from gemini_brain.tools.formatters import (
    MISSING_DISPLAY,
    format_aed,
    _format_metric_display,
    _is_count_key,
    _is_percent_key,
    _format_period,
    _get_any,
    _is_display_noise_key,
    render_table_block,
)
from gemini_brain.utils.ranking import extract_direction_from_text

CANVAS_MAX_ROWS = 50
XLSX_MAX_ROWS = 10_000
MAX_CHART_CATEGORIES = 12
MAX_CANVAS_COLUMNS = 8
#: 7 named slices + "Other" — matches the 7 categorical slots in theme.py, so
#: no slice ever repeats a color.
MAX_PIE_SLICES = 8
PART_TO_WHOLE = ("pie", "donut")

LIST_KEYS = (
    "items", "results", "invoices", "bills", "transactions", "contacts",
    "data", "rows", "records", "vendors", "customers",
)
_ENVELOPE_KEYS = frozenset({"code", "message", "success", "status"})
#: Keys that describe the report rather than measure anything — never a KPI tile.
_META_KEYS = frozenset({"report", "period", "statement", "currency", "entity", "organisation",
                        "organization", "title", "generated_at", "as_of", "basis"})
_DATE_KEY_HINTS = ("date", "month", "period", "year", "week", "label")
_LABEL_KEY_HINTS = (
    "name", "contact_name", "customer", "vendor", "category", "account",
    "label", "month", "date", "invoice_number", "bill_number",
)
#: Columns every semantic row carries (the org it came from, its currency).
#: They label a chart only when nothing else can: a supplier report whose
#: rows also hold organization_name is by supplier, not by org.
_ORG_LABEL_KEYS = frozenset({"organization_name", "organisation_name", "org_name", "organization",
                             "organisation", "company_name", "entity", "currency"})
_AMOUNT_KEY_HINTS = (
    "amount", "total", "balance", "income", "expense", "revenue",
    "value", "count", "cashflow", "tax", "sales", "spend",
)


#: Abbreviations that must stay upper-case in labels ("vat_amount" -> "VAT Amount").
_ACRONYMS = {"vat", "gst", "tds", "trn", "cogs", "ebitda", "ar", "ap", "aed", "usd", "inr", "id", "ytd", "mtd", "qtd", "fy"}


def _humanize(key: Any) -> str:
    """Column key to reader label: "vat_amount" -> "VAT Amount"."""
    words = re.split(r"[_\s]+", str(key or "").strip())
    return " ".join(w.upper() if w.lower() in _ACRONYMS else w[:1].upper() + w[1:].lower() for w in words if w)


def _as_float(v: Any) -> Optional[float]:
    if isinstance(v, bool) or v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v)
    if isinstance(v, str):
        s = v.strip()
        # Accounting negative: "(1,234.00)" / "AED (1,234.00)" means -1234.
        negative = "(" in s and s.endswith(")")
        cleaned = (
            s.replace("(", "").replace(")", "")
            .replace(",", "")
            .replace("AED", "")
            .replace("INR", "")
            .replace("USD", "")
            .replace("£", "")
            .replace("€", "")
            .replace("₹", "")
            .replace("$", "")
            .replace("%", "")
            .strip()
        )
        try:
            n = float(cleaned)
        except ValueError:
            return None
        return -abs(n) if negative else n
    return None


def _first_number(*sources: tuple) -> Optional[float]:
    """First key present with a numeric value, across (dict, keys) sources in order.

    Replaces `a.get(x) or a.get(y) or ...` chains, which skip a real 0 and fall
    through to the next key — revenue of 0 used to come back as gross profit
    and still be labelled "Total Revenue".
    """
    for blob, keys in sources:
        if not isinstance(blob, dict):
            continue
        for key in keys:
            if key in blob:
                n = _as_float(blob.get(key))
                if n is not None:
                    return n
    return None


_MONTH_NAME = (
    r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?"
    r"|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\.?"
)
_DATE_VALUE = re.compile(
    r"^\s*(?:"
    r"(?:19|20)\d{2}(?:[-/.]\d{1,2}(?:[-/.]\d{1,2})?)?"   # 2026, 2026-03, 2026-03-31
    r"|\d{1,2}[-/.]\d{1,2}[-/.]\d{2,4}"                    # 31/03/2026
    rf"|\d{{1,2}}\s+{_MONTH_NAME}(?:\s+\d{{2,4}})?"          # 31 Mar 2026
    rf"|{_MONTH_NAME}(?:[\s'-]+\d{{2,4}})?"                   # Mar, March 2026
    r"|(?:q[1-4]|h[12]|fy)\s*[-']?\s*(?:\d{2,4})?"         # Q1 2026, FY26
    r")\s*(?:T[\d:.]+Z?)?\s*$",
    re.IGNORECASE,
)


def _looks_date_label(key: str, samples: Sequence[str]) -> bool:
    k = (key or "").lower()
    if any(h in k for h in _DATE_KEY_HINTS):
        return True
    if not samples:
        return False
    # Real date shapes only. "Customer 1" / "Branch 12" also have a digit and
    # a space, and used to be read as a time axis (unsorted, never a pie).
    dateish = sum(1 for s in samples[:8] if _DATE_VALUE.search(str(s)))
    return dateish >= max(1, min(3, len(samples[:8]) // 2))


def _hinted_label_key(columns: List[str]) -> Optional[str]:
    lower = {c.lower(): c for c in columns}
    for hint in _LABEL_KEY_HINTS:
        if hint in lower and not _is_display_noise_key(lower[hint]):
            return lower[hint]
    for hint in _LABEL_KEY_HINTS:
        for lk, orig in lower.items():
            if hint in lk and not lk.endswith("_id") and lk != "id" and not _is_display_noise_key(orig):
                return orig
    return None


def _first_plain_key(columns: List[str]) -> Optional[str]:
    for c in columns:
        cl = c.lower()
        if not cl.endswith("_id") and cl != "id" and not _is_display_noise_key(c):
            return c
    return None


def _pick_label_key(columns: List[str]) -> Optional[str]:
    # "organization_name" holds "name", and semantic rows list it first, so
    # it used to beat "vendor_name": every bar of a supplier chart read as the org.
    party = [c for c in columns if c.lower() not in _ORG_LABEL_KEYS]
    return (_hinted_label_key(party) or _hinted_label_key(columns)
            or _first_plain_key(party) or _first_plain_key(columns)
            or (columns[0] if columns else None))


def _is_id_column(col: str) -> bool:
    cl = (col or "").lower().strip()
    return cl == "id" or cl.endswith("_id") or cl.startswith("id_")


def _is_unit_mismatched_column(col: str) -> bool:
    """A day-count/age column doesn't share a scale with a money column — a
    grouped bar chart mixing e.g. 'days_overdue' (0-300) with 'amount' (AED
    100k+) makes the money bars unreadable and the day bars invisible. Token
    match, not substring: 'age' alone would also catch 'average'/'manage'."""
    tokens = re.split(r"[_\s]+", (col or "").lower())
    return any(t in ("day", "days", "age") for t in tokens)


def _pick_numeric_keys(columns: List[str], rows: List[Dict[str, Any]], label_key: Optional[str]) -> List[str]:
    ranked: List[str] = []
    for hint in _AMOUNT_KEY_HINTS:
        for c in columns:
            if c == label_key or c in ranked or _is_id_column(c) or _is_display_noise_key(c):
                continue
            if hint in c.lower():
                ranked.append(c)
    for c in columns:
        if c == label_key or c in ranked or _is_id_column(c) or _is_display_noise_key(c) or _is_unit_mismatched_column(c):
            continue
        nums = [_as_float(r.get(c)) for r in rows[:20]]
        if sum(v is not None for v in nums) >= max(1, len(nums) // 2):
            ranked.append(c)
    return ranked[:4]


def _prefer_queried(keys: List[str], query: str) -> List[str]:
    """Move the measure the user named ("pie of tax by customer") to the front,
    so it becomes the primary series instead of whichever column ranked first."""
    words = set(re.findall(r"[a-z]+", (query or "").lower())) - {"total", "amount"}
    named = [k for k in keys if set(re.split(r"[_\s]+", k.lower())) & words]
    return named + [k for k in keys if k not in named]


_PNL_QUERY = re.compile(r"\b(?:profit\s*(?:and|&|/)\s*loss|p\s*(?:&|and)\s*l|income statement)\b", re.IGNORECASE)


def _statement_keys(columns: List[str], query: str) -> List[str]:
    """Revenue and net profit, when the rows are a profit and loss over time and the question names the statement
    and no single line of it. Otherwise []: the usual ranking put minor lines (operating expenses) first."""
    if not _PNL_QUERY.search(query or "") or not {"revenue", "net_profit"} <= set(columns):
        return []
    words = set(re.findall(r"[a-z]+", _PNL_QUERY.sub(" ", query.lower())))
    if words & {"cost", "costs", "expense", "expenses", "gross", "margin", "cogs"}:
        return []
    return ["revenue", "net_profit"]


def _same_unit(keys: List[str]) -> List[str]:
    """Keep only measures in the primary measure's unit (count vs money) — a
    count bar beside an AED 100k bar on one axis is invisible and misleading."""
    if not keys:
        return keys
    def unit(key: str) -> tuple:
        return _is_count_key(key), _is_percent_key(key)
    return [k for k in keys if unit(k) == unit(keys[0])]


_EXPLICIT_COUNT_PATTERNS = (
    re.compile(r"\b(?:top|bottom|first|last)\s+(\d+)\b", re.IGNORECASE),
    re.compile(r"\b(\d+)\s+(?:largest|smallest|highest|lowest|biggest|top|most|least)\b", re.IGNORECASE),
    re.compile(r"\b(?:top|bottom|first|last|highest|lowest|best|worst)?\s*(\d+)\s*(?:customers?|clients?|vendors?|suppliers?|items?|products?|categories|accounts?|records?|rows?)\b", re.IGNORECASE),
    re.compile(r"\b(?:show|display|give|list|plot|graph|chart|for)\s+(?:me\s+)?(?:the\s+)?(?:top\s+)?(\d+)\b", re.IGNORECASE),
)


def _extract_explicit_count(query: str) -> Optional[int]:
    if not isinstance(query, str) or not query.strip():
        return None
    for p in _EXPLICIT_COUNT_PATTERNS:
        m = p.search(query)
        if m:
            v = m.group(1)
            if v and v.isdigit():
                val = int(v)
                if 1 <= val <= 100:
                    return val
    return None


def _top_n_with_other(categories: List[str], series: List[Dict[str, Any]], n: int) -> tuple[List[str], List[Dict[str, Any]]]:
    if len(categories) <= n:
        return categories, series
    primary = series[0]["data"] if series else []
    indexed = list(range(len(categories)))
    indexed.sort(key=lambda i: float(primary[i] if i < len(primary) and primary[i] is not None else 0), reverse=True)
    keep = indexed[: n - 1]
    rest = indexed[n - 1:]
    new_cats = [categories[i] for i in keep] + ["Other"]
    new_series = []
    for s in series:
        data = s.get("data") or []
        kept = [data[i] if i < len(data) else None for i in keep]
        rest_vals = [float(data[i]) for i in rest if i < len(data) and data[i] is not None]
        other = sum(rest_vals) if rest_vals else None
        new_series.append({"name": s.get("name") or "Value", "data": kept + [other]})
    return new_cats, new_series


def _pick_chart_type(query: str, categories: List[str], series: List[Dict[str, Any]], hint: Optional[str]) -> str:
    if hint in PART_TO_WHOLE and len(series) == 1 and len(categories) <= MAX_PIE_SLICES:
        return hint
    if hint in ("bar", "line", "area"):
        return hint
    timeish = _is_time_axis(categories)
    if timeish:
        # Grouped bars match the P&L live-preview mock; a single series still reads as a trend.
        return "bar" if len(series) >= 2 else "line"
    return "bar"


def _unwrap_list(data: Any) -> Any:
    if isinstance(data, dict):
        for k in LIST_KEYS:
            if k in data and isinstance(data[k], list):
                return data[k]
    return data


def _period_from(data: Any) -> Optional[str]:
    if not isinstance(data, dict):
        return None
    summary = data.get("summary") if isinstance(data.get("summary"), dict) else {}
    for blob in (data, summary):
        raw = blob.get("period")
        if isinstance(raw, str) and raw.strip():
            return raw.strip()
        for key in ("period", "dateRange", "date_range", "daterange"):
            period = _format_period(blob.get(key))
            if period:
                return period
            nested = blob.get(key)
            if isinstance(nested, dict):
                label = nested.get("label")
                if isinstance(label, str) and label.strip():
                    return label.strip()
                start = _get_any(nested, "start", "start_date", "from", default="")
                end = _get_any(nested, "end", "end_date", "to", default="")
                if start or end:
                    return f"{start} to {end}".strip(" to")
    return None


_FS_HINTS = frozenset({
    "revenue", "expenses", "expense", "net_profit", "gross_profit",
    "total_revenue", "total_expenses", "profit_and_loss", "income",
    "cogs", "cost_of_goods", "operating_income", "margin_pct",
    "profit_margin_pct",
})
_MONTHLY_LIST_KEYS = (
    "monthly", "monthly_breakdown", "months", "by_month", "month_wise",
)
_REV_KEY_HINTS = ("revenue", "income", "sales", "total_revenue")
_EXP_KEY_HINTS = ("expense", "expenses", "cost", "total_expenses")
_NET_KEY_HINTS = ("net_profit", "net_income", "profit", "net")
_LABEL_ROW_HINTS = ("month", "name", "label", "period", "date", "account_name")


def _looks_like_financial_statement(data: Any) -> bool:
    if not isinstance(data, dict):
        return False
    keys = {str(k).lower() for k in data}
    if keys & _FS_HINTS:
        return True
    summary = data.get("summary")
    if isinstance(summary, dict) and ({str(k).lower() for k in summary} & _FS_HINTS):
        return True
    stmt = str(data.get("statement") or "").lower()
    return any(tok in stmt for tok in ("profit", "loss", "balance", "cash"))


#: Strips a trailing delivery-format request ("... as a word document", "...
#: as pdf") off a query used as a title fallback — the title is meant to name
#: the report, not echo back the user's file-format instruction to the file
#: itself. Anchored to the end so it only ever removes a trailing phrase.
_TITLE_FORMAT_STRIP = re.compile(
    r"\s*\b(?:as|to|in)\s+(?:a\s+|an\s+|the\s+)?"
    r"(?:pdf|csv|excel|xlsx|spreadsheet|workbook|word\s+doc(?:ument)?|docx|"
    r"powerpoint|pptx|slides?|presentation|markdown|\.?md)\b\.?\s*$",
    re.IGNORECASE,
)


def _title_from(data: Any, query: str) -> str:
    if isinstance(data, dict):
        report = data.get("report")
        if isinstance(report, str) and report.strip() and "_" not in report:
            return report.strip()
        stmt = str(data.get("statement") or "").lower()
        if "profit" in stmt or "loss" in stmt:
            return "Profit & Loss Statement"
        if "balance" in stmt:
            return "Balance Sheet"
        if "cash" in stmt:
            return "Cash Flow Statement"
        if _looks_like_financial_statement(data):
            return "Profit & Loss Statement"
    q = (query or "").strip()
    q = _TITLE_FORMAT_STRIP.sub("", q).strip()
    q = _TITLE_CHART_SUFFIX.sub("", _TITLE_REQUEST_STRIP.sub("", q))
    q = re.sub(r"\s{2,}", " ", _TITLE_FORM_WORDS.sub(" ", q)).strip(" ?.!,:")
    q = _TITLE_TRAILING_COURTESY.sub("", q).strip(" ?.!,:")
    q = _title_case(q)
    if q:
        return q[:80]
    return "Accutax report"


#: Leading request phrasing ("can you show me a donut chart of ...") that
#: names what the user wants done, not what the report is about. Applied
#: repeatedly from the start, so "please show me the top" strips fully.
_TITLE_REQUEST_STRIP = re.compile(
    r"^(?:\s*(?:please|kindly|can you|could you|would you|i want|i need|i'd like|"
    r"show|give|get|list|display|generate|create|make|build|prepare|plot|draw|"
    r"visuali[sz]e|export|send|download|me|us|all|a|an|the|my|our|"
    r"(?:pie|donut|doughnut|bar|column|line|area)|charts?|graphs?|plots?|"
    r"of|for|showing|with|on)\b)+",
    re.IGNORECASE,
)
_TITLE_TRAILING_COURTESY = re.compile(
    r"(?:[\s,]+(?:please|pls|plz|kindly|thanks|thank\s+you|asap))+$", re.IGNORECASE,
)
_TITLE_CHART_SUFFIX = re.compile(
    r"\s+(?:in|as|on|using|with)\s+(?:a\s+|an\s+|the\s+)?"
    r"(?:pie|donut|doughnut|bar|column|line|area)?\s*(?:charts?|graphs?|plots?)\s*$",
    re.IGNORECASE,
)
#: Chart-form words left anywhere in a title ("VAT by month line chart",
#: "breakdown chart of sales", "stacked bar of …"): the title names the subject.
_TITLE_FORM_WORDS = re.compile(
    r"^(?:(?:horizontal|stacked|pie|donut|doughnut|bar|column|line|area|waterfall)\s+)*"
    r"(?:charts?|graphs?|plots?|bars?|columns?)\s+of\b"                        # "stacked bar of …"
    r"|\b(?:(?:horizontal|stacked|pie|donut|doughnut|bar|column|line|area|waterfall|trend)\s+)*"
    r"(?:charts?|graphs?|plots?)\b"                                            # "… line chart"
    r"|\s+(?:trend\s+)?(?:line|bar|area|pie|donut|waterfall)$",                # "revenue trend line"
    re.IGNORECASE,
)
_SMALL_WORDS = frozenset({"a", "an", "and", "as", "at", "by", "for", "in", "of", "on", "or", "the", "to", "vs", "with"})


def _title_case(text: str) -> str:
    """"sales by customer" -> "Sales by Customer"; acronyms like P&L/VAT kept."""
    words = text.split()
    out = []
    for i, w in enumerate(words):
        if any(ch.isupper() for ch in w[1:]) or w.isupper():
            out.append(w)
        elif w.lower() in _ACRONYMS:
            out.append(w.upper())
        elif i and w.lower() in _SMALL_WORDS:
            out.append(w.lower())
        else:
            out.append(w[:1].upper() + w[1:])
    return " ".join(out)


def _pick_row_key(row: Dict[str, Any], hints: Sequence[str]) -> Optional[str]:
    lower = {str(k).lower(): k for k in row}
    for hint in hints:
        if hint in lower:
            return lower[hint]
        for lk, orig in lower.items():
            if hint in lk:
                return orig
    return None


def _money_cell(key: str, value: Optional[float]) -> str:
    """Display text for a money cell; a value the source did not give shows as "—"."""
    if value is None:
        return MISSING_DISPLAY
    return _format_metric_display(key, value)[0]


def _line_items_from_section(section: Any) -> List[Dict[str, Any]]:
    if isinstance(section, list):
        return [x for x in section if isinstance(x, dict)]
    if not isinstance(section, dict):
        return []
    for key in ("line_items", "items", "accounts", "rows"):
        raw = section.get(key)
        if isinstance(raw, list):
            return [x for x in raw if isinstance(x, dict)]
    items: List[Dict[str, Any]] = []
    for k, v in section.items():
        if str(k).lower() in {"total", "amount", "net", "value", "line_items", "items", "accounts", "rows"}:
            continue
        n = _as_float(v)
        if n is None:
            continue
        items.append({"name": str(k).replace("_", " ").title(), "amount": n})
    return items


def _section_total(section: Any) -> Optional[float]:
    if isinstance(section, (int, float)) and not isinstance(section, bool):
        return float(section)
    if not isinstance(section, dict):
        return _as_float(section)
    for key in ("total", "amount", "net", "value", "total_revenue", "total_expenses"):
        n = _as_float(section.get(key))
        if n is not None:
            return n
    # No stated total: sum the line items, skipping any row that is itself a
    # subtotal/total (summing those alongside their parts double-counts).
    values = []
    for item in _line_items_from_section(section):
        label = str(item.get("name") or item.get("account_name") or item.get("label") or "").lower()
        if re.search(r"\b(?:sub)?total\b", label):
            continue
        n = _first_number((item, ("amount", "total", "net_amount", "value")))
        if n is not None:
            values.append(n)
    return round(sum(values), 2) if values else None


def _monthly_rows(data: Dict[str, Any]) -> List[Dict[str, Any]]:
    blobs: List[Any] = [data]
    if isinstance(data.get("summary"), dict):
        blobs.append(data["summary"])
    for blob in blobs:
        if not isinstance(blob, dict):
            continue
        for key in _MONTHLY_LIST_KEYS:
            raw = blob.get(key)
            if isinstance(raw, list) and raw and isinstance(raw[0], dict):
                return [r for r in raw if isinstance(r, dict)]
    return []


#: Flat totals the Accutax /report/profit-loss endpoint returns, in statement
#: order: (key, label, side). Income lines add to profit, cost lines subtract.
_FLAT_PNL_LINES = (
    ("operating_income", "Operating Income", "income"),
    ("non_operating_income", "Non-Operating Income", "income"),
    ("cost_of_goods_sold", "Cost of Goods Sold", "cost"),
    ("operating_expense", "Operating Expenses", "cost"),
    ("non_operating_expense", "Non-Operating Expenses", "cost"),
)


def _flat_pnl_sections(data: Dict[str, Any]) -> Optional[tuple[Dict[str, Any], Dict[str, Any]]]:
    """Revenue and expense sections for a flat Accutax P&L, or None for any other shape.

    That payload has no "revenue" key: revenue is operating plus non-operating
    income, and expenses are cost of goods sold plus operating and
    non-operating expenses. Read literally, the statement lost its revenue
    line and the report showed only expenses and net profit.
    """
    if _as_float(data.get("operating_income")) is None or isinstance(data.get("revenue"), dict):
        return None
    sections: Dict[str, List[Dict[str, Any]]] = {"income": [], "cost": []}
    for key, label, side in _FLAT_PNL_LINES:
        amount = _as_float(data.get(key))
        # A zero line is noise, except operating income, which anchors revenue.
        if amount is None or (amount == 0 and key != "operating_income"):
            continue
        sections[side].append({"name": label, "amount": amount})
    revenue = {"line_items": sections["income"],
               "total": round(sum(i["amount"] for i in sections["income"]), 2)}
    expenses = {"line_items": sections["cost"],
                "total": round(sum(i["amount"] for i in sections["cost"]), 2)}
    return revenue, expenses


def _from_financial_statement(
    data: Dict[str, Any], chart_hint: Optional[str] = None,
) -> tuple[List[Dict[str, Any]], List[Dict[str, Any]], List[Dict[str, Any]], Optional[str]]:
    """KPIs, grouped-bar charts, and line-item tables from nested P&L payloads."""
    flat = _flat_pnl_sections(data)
    if flat is not None:
        data = {**data, "revenue": flat[0], "expenses": flat[1]}
    summary = data.get("summary") if isinstance(data.get("summary"), dict) else {}
    revenue_section = data.get("revenue") if isinstance(data.get("revenue"), dict) else data.get("income")
    expense_section = data.get("expenses") if isinstance(data.get("expenses"), dict) else data.get("expense")

    # Only keys that actually mean revenue / expenses / net profit. Gross or
    # operating profit is a different figure, so it never stands in for one of
    # these under their label; it gets its own label below instead.
    rev_total = _section_total(revenue_section)
    if rev_total is None:
        rev_total = _first_number(
            (summary, ("total_revenue", "totalRevenue", "revenue", "total_income", "totalIncome")),
            (data, ("total_revenue", "totalRevenue", "revenue", "total_income", "totalIncome", "income")),
        )
    exp_total = _section_total(expense_section)
    if exp_total is None:
        exp_total = _first_number(
            (summary, ("total_expenses", "totalExpenses", "total_expense", "totalExpense", "expenses",
                       "operating_expense", "operatingExpense")),
            (data, ("total_expenses", "totalExpenses", "total_expense", "totalExpense", "expenses",
                    "operating_expense", "operatingExpense", "expense")),
        )
    # A statement that only lists months still has totals: the sum of the months,
    # but only when every month has the figure (a gap would understate it).
    monthly_rows = _monthly_rows(data)
    if monthly_rows and (rev_total is None or exp_total is None):
        for which, hints in (("rev", _REV_KEY_HINTS), ("exp", _EXP_KEY_HINTS)):
            key = _pick_row_key(monthly_rows[0], hints)
            values = [_as_float(r.get(key)) for r in monthly_rows] if key else []
            if values and all(v is not None for v in values):
                if which == "rev" and rev_total is None:
                    rev_total = round(sum(values), 2)
                elif which == "exp" and exp_total is None:
                    exp_total = round(sum(values), 2)
    net = _first_number(
        (data, ("net_profit", "netProfitLoss", "net_profit_loss", "net_income", "netIncome")),
        (summary, ("net_profit", "netProfitLoss", "net_profit_loss", "net_income", "netIncome")),
    )
    net_label = "Net Profit"
    if net is None and rev_total is not None and exp_total is not None:
        net = round(rev_total - exp_total, 2)
    if net is None:
        net = _first_number(
            (data, ("operating_profit", "operatingProfit")),
            (summary, ("operating_profit", "operatingProfit")),
        )
        if net is not None:
            net_label = "Operating Profit"
    margin = _first_number(
        (data, ("margin_pct", "profit_margin_pct")),
        (summary, ("profit_margin_pct", "margin_pct")),
    )
    if margin is None and rev_total and net is not None:
        margin = round((net / rev_total) * 100, 1)

    kpis: List[Dict[str, Any]] = []
    if rev_total is not None:
        kpis.append({
            "label": "Total Revenue",
            "value": rev_total,
            "formatted": _format_metric_display("total_revenue", rev_total)[0],
        })
    if exp_total is not None:
        kpis.append({
            "label": "Total Expenses",
            "value": exp_total,
            "formatted": _format_metric_display("total_expenses", exp_total)[0],
        })
    if net is not None:
        kpis.append({
            "label": net_label,
            "value": net,
            "formatted": _format_metric_display("net_profit", net)[0],
        })
    if margin is not None:
        kpis.append({
            "label": "Margin",
            "value": margin,
            "formatted": f"{margin:.1f}%",
        })

    charts: List[Dict[str, Any]] = []
    tables: List[Dict[str, Any]] = []

    monthly = _monthly_rows(data)
    if monthly:
        label_key = _pick_row_key(monthly[0], _LABEL_ROW_HINTS) or next(iter(monthly[0]), None)
        rev_key = _pick_row_key(monthly[0], _REV_KEY_HINTS)
        exp_key = _pick_row_key(monthly[0], _EXP_KEY_HINTS)
        net_key = _pick_row_key(monthly[0], _NET_KEY_HINTS)
        categories = [str(r.get(label_key) or "-") for r in monthly]
        series: List[Dict[str, Any]] = []
        if rev_key:
            series.append({"name": "Revenue", "data": [_as_float(r.get(rev_key)) for r in monthly]})
        if exp_key:
            series.append({"name": "Expenses", "data": [_as_float(r.get(exp_key)) for r in monthly]})
        if series:
            # pie/donut is applied later by apply_chart_hint, which knows how
            # to turn a monthly series pair into a share-of-total chart.
            ctype = chart_hint if chart_hint in ("line", "area", "bar") else "bar"
            chart = {
                "chart_type": ctype,
                "title": "Monthly Revenue vs Expenses",
                "x_label": "",
                "y_label": "",
                "categories": categories,
                "series": series,
                "caption": None,
            }
            # The one-line "so what" is added later from validated values
            # (insights.chart_takeaway), not here.
            charts.append(chart)
        cols = [{"key": "month", "label": "Month", "align": "left"}]
        raw_rows = []
        table_rows = []
        if rev_key:
            cols.append({"key": "revenue", "label": "Revenue", "align": "right"})
        if exp_key:
            cols.append({"key": "expenses", "label": "Expenses", "align": "right"})
        if net_key or (rev_key and exp_key):
            cols.append({"key": "net_profit", "label": "Net Profit", "align": "right"})
        for r in monthly:
            month = str(r.get(label_key) or "-")
            rv = _as_float(r.get(rev_key)) if rev_key else None
            ev = _as_float(r.get(exp_key)) if exp_key else None
            nv = _as_float(r.get(net_key)) if net_key else None
            if nv is None and rv is not None and ev is not None:
                nv = round(rv - ev, 2)
            row = {"month": month}
            raw = {"month": month}
            if rev_key:
                row["revenue"] = _money_cell("revenue", rv)
                raw["revenue"] = rv
            if exp_key:
                row["expenses"] = _money_cell("expenses", ev)
                raw["expenses"] = ev
            if "net_profit" in {c["key"] for c in cols}:
                row["net_profit"] = _money_cell("net_profit", nv)
                raw["net_profit"] = nv
            table_rows.append(row)
            raw_rows.append(raw)
        tables.append({
            "title": "Monthly Breakdown",
            "columns": cols,
            "rows": table_rows,
            "total_rows": len(table_rows),
            "truncated": False,
            "raw_rows": raw_rows,
        })

    if not charts and rev_total is not None and exp_total is not None:
        ctype = chart_hint if chart_hint in ("bar", "pie", "donut", "line", "area") else "bar"
        charts.append({
            "chart_type": ctype,
            "title": "Revenue vs Expenses",
            "x_label": "",
            "y_label": "",
            "categories": ["Revenue", "Expenses"],
            "series": [{"name": "Amount", "data": [rev_total, exp_total]}],
            "caption": None,
        })

    line_rows: List[Dict[str, Any]] = []
    raw_line: List[Dict[str, Any]] = []
    for section_name, section in (("Revenue", revenue_section), ("Expenses", expense_section)):
        for item in _line_items_from_section(section):
            label = str(item.get("name") or item.get("account_name") or item.get("label") or "Item")
            amount = _first_number((item, ("amount", "total", "net_amount", "value")))
            if amount is None:
                continue
            pct = f"{(amount / rev_total * 100):.1f}%" if rev_total else MISSING_DISPLAY
            line_rows.append({
                "line_item": label,
                "amount": _format_metric_display("amount", amount)[0],
                "pct_revenue": pct,
            })
            raw_line.append({"line_item": label, "amount": amount, "pct_revenue": pct, "section": section_name})
    if not line_rows:
        results = data.get("results")
        if isinstance(results, list):
            for item in results:
                if not isinstance(item, dict):
                    continue
                label = str(item.get("account_name") or item.get("name") or item.get("account_code") or "Item")
                amount = _first_number((item, ("net_amount", "amount", "total")))
                if amount is None:
                    continue
                pct = f"{(amount / rev_total * 100):.1f}%" if rev_total else MISSING_DISPLAY
                line_rows.append({
                    "line_item": label,
                    "amount": _format_metric_display("amount", amount)[0],
                    "pct_revenue": pct,
                })
                raw_line.append({"line_item": label, "amount": amount, "pct_revenue": pct})
    if rev_total is not None:
        line_rows.insert(0, {
            "line_item": "Total Revenue",
            "amount": _format_metric_display("total_revenue", rev_total)[0],
            "pct_revenue": "100%",
        })
        raw_line.insert(0, {"line_item": "Total Revenue", "amount": rev_total, "pct_revenue": "100%"})
    if net is not None:
        line_rows.append({
            "line_item": net_label,
            "amount": _format_metric_display("net_profit", net)[0],
            "pct_revenue": f"{margin:.1f}%" if margin is not None else MISSING_DISPLAY,
        })
        raw_line.append({"line_item": net_label, "amount": net, "pct_revenue": margin})

    if line_rows:
        tables.append({
            "title": "Line Items",
            "columns": [
                {"key": "line_item", "label": "Line Item", "align": "left"},
                {"key": "amount", "label": "Amount", "align": "right"},
                {"key": "pct_revenue", "label": "% of Revenue", "align": "right"},
            ],
            "rows": line_rows[:CANVAS_MAX_ROWS],
            "total_rows": len(line_rows),
            "truncated": len(line_rows) > CANVAS_MAX_ROWS,
            "raw_rows": raw_line[:XLSX_MAX_ROWS],
        })

    # The bridge is always a secondary chart; a "waterfall" request moves it
    # to the front in apply_chart_hint.
    bridge, bridge_note = _profit_bridge(rev_total, expense_section, net, net_label)
    if bridge:
        charts.append(bridge)
    return kpis, charts, tables, bridge_note


#: Named cost steps in a bridge before the smallest fold into "Other costs".
_BRIDGE_MAX_STEPS = 6


def _profit_bridge(
    rev_total: Optional[float],
    expense_section: Any,
    net: Optional[float],
    net_label: str,
) -> tuple[Optional[Dict[str, Any]], Optional[str]]:
    """Revenue → each cost → net profit, as a waterfall.

    Built only from the statement's own figures. If the costs listed do not
    close the gap between revenue and net profit, the difference is shown as
    its own step ("Other income / costs") and a note says so — the bridge
    always adds up, and never hides the gap.
    """
    if rev_total is None or net is None or net_label != "Net Profit":
        return None, None
    items = []
    for item in _line_items_from_section(expense_section):
        label = str(item.get("name") or item.get("account_name") or item.get("label") or "").strip()
        if not label or re.search(r"\b(?:sub)?total\b", label, re.IGNORECASE):
            continue
        amount = _first_number((item, ("amount", "total", "net_amount", "value")))
        if amount is not None and amount != 0:
            items.append((label, abs(amount)))
    if len(items) < 2:
        return None, None
    items.sort(key=lambda p: p[1], reverse=True)
    if len(items) > _BRIDGE_MAX_STEPS:
        rest = round(sum(v for _, v in items[_BRIDGE_MAX_STEPS - 1:]), 2)
        items = items[: _BRIDGE_MAX_STEPS - 1] + [("Other costs", rest)]
    categories = ["Revenue"] + [label for label, _ in items]
    values: List[float] = [round(rev_total, 2)] + [-v for _, v in items]
    note = None
    residual = round(net - (rev_total - sum(v for _, v in items)), 2)
    if abs(residual) >= 0.01:
        categories.append("Other income / costs")
        values.append(residual)
        note = (
            "The profit bridge includes an \"Other income / costs\" step of "
            f"{format_aed(residual)}: the listed costs do not fully explain the gap between revenue and net profit."
        )
    categories.append("Net Profit")
    values.append(round(net, 2))
    return {
        "chart_type": "waterfall",
        "title": "Profit Bridge",
        "x_label": "",
        "y_label": "AED",
        "categories": categories,
        "series": [{"name": "Amount", "data": values}],
        "total_indices": [0, len(values) - 1],
        "caption": None,
    }, note


def _is_id_label(label: str) -> bool:
    lbl = (label or "").lower().strip()
    return (
        lbl.endswith(" id")
        or lbl.startswith("id ")
        or lbl == "id"
        or lbl.endswith("_id")
        or lbl.startswith("user ")
        or lbl.startswith("org ")
        or lbl.startswith("organization ")
    )


def _chart_from_kpis(kpis: List[Dict[str, Any]], chart_hint: Optional[str] = None) -> Optional[Dict[str, Any]]:
    numeric = [
        k for k in kpis
        if k.get("value") is not None
        and "margin" not in str(k.get("label") or "").lower()
        and not _is_id_label(str(k.get("label") or ""))
    ]
    if numeric:
        # One axis, one unit: "Total Income" (AED 1.6M) beside "Invoice Count"
        # (1,275) would flatten the count to an invisible sliver.
        first_is_count = _is_count_key(str(numeric[0].get("label") or ""))
        numeric = [k for k in numeric if _is_count_key(str(k.get("label") or "")) == first_is_count]
    if len(numeric) < 2:
        return None
    cats = [str(k.get("label") or "Value") for k in numeric[:8]]
    vals = [float(k["value"]) for k in numeric[:8]]
    # line/area/pie across unrelated KPIs is applied (or refused, with a note)
    # by apply_chart_hint; the builder only states the neutral form.
    return {
        "chart_type": "bar",
        "title": KPI_CHART_TITLE,
        "x_label": "",
        "y_label": "",
        "categories": cats,
        "series": [{"name": "Amount", "data": vals}],
        "caption": None,
    }


def _chart_from_block(block: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Copy a formatter `chart` block into ReportSpec shape."""
    if not isinstance(block, dict):
        return None
    if block.get("categories") and block.get("series"):
        return {
            "chart_type": (block.get("chart_type") or "bar").lower(),
            "title": block.get("title") or "Chart",
            "x_label": block.get("x_label") or "",
            "y_label": block.get("y_label") or "",
            "categories": list(block["categories"]),
            "series": [
                {"name": s.get("name") or "Value", "data": [_as_float(v) for v in (s.get("data") or [])]}
                for s in block["series"] if isinstance(s, dict)
            ],
            "caption": block.get("caption"),
        }
    data = block.get("data") if isinstance(block.get("data"), dict) else {}
    labels = data.get("labels") or block.get("labels")
    datasets = data.get("datasets") or block.get("datasets")
    if not labels or not isinstance(datasets, list) or not datasets:
        return None
    series = []
    for ds in datasets:
        if not isinstance(ds, dict):
            continue
        series.append({
            "name": ds.get("label") or ds.get("name") or "Value",
            "data": [_as_float(v) for v in (ds.get("data") or [])[: len(labels)]],
        })
    if not series:
        return None
    return {
        "chart_type": str(data.get("chartType") or block.get("chart_type") or "bar").lower().replace("column", "bar"),
        "title": block.get("title") or data.get("title") or "Chart",
        "x_label": block.get("x_label") or "",
        "y_label": block.get("y_label") or "",
        "categories": list(labels),
        "series": series,
    }


def _kpis_from_dict(data: Dict[str, Any]) -> List[Dict[str, Any]]:
    items: List[Dict[str, Any]] = []
    for k, v in data.items():
        if k in _ENVELOPE_KEYS or k.lower() in _META_KEYS:
            continue
        kl = str(k).lower().strip()
        if kl == "id" or kl.endswith("_id") or kl.startswith("id_") or _is_display_noise_key(k):
            continue
        if isinstance(v, dict) and k.lower() in {"summary", "totals", "metrics", "result"}:
            for sk, sv in v.items():
                if isinstance(sv, (dict, list)) or _format_period(sv) is not None or _is_display_noise_key(sk):
                    continue
                display, raw, numeric = _format_metric_display(sk, sv)
                items.append({
                    "label": _humanize(sk),
                    "value": raw if numeric and raw is not None else None,
                    "formatted": display,
                })
            continue
        if isinstance(v, (dict, list)):
            continue
        if _format_period(v) is not None:
            continue
        display, raw, numeric = _format_metric_display(k, v)
        items.append({
            "label": _humanize(k),
            "value": raw if numeric and raw is not None else None,
            "formatted": display,
        })
    return items[:12]


def _chart_from_graph_data(graph: Dict[str, Any], query: str, hint: Optional[str]) -> Optional[Dict[str, Any]]:
    labels = list(graph.get("labels") or [])
    if not labels:
        return None

    def nums(key_opts: tuple[str, ...]) -> List[float]:
        arr = None
        for k in key_opts:
            if k in graph:
                arr = graph.get(k)
                break
        arr = arr or []
        return [_as_float(arr[i]) if i < len(arr) else None for i in range(len(labels))]

    series = []
    income = nums(("incomeValues", "income_values", "incomevalues", "income"))
    expense = nums(("expenseValues", "expense_values", "expensevalues", "expense"))
    cashflow = nums(("cashflowValues", "cashflow_values", "cashflowvalues", "cashflow"))
    if any(income):
        series.append({"name": "Income", "data": income})
    if any(expense):
        series.append({"name": "Expense", "data": expense})
    if any(cashflow):
        series.append({"name": "Cash Flow", "data": cashflow})
    if not series:
        # Any remaining numeric arrays keyed beside labels.
        for k, v in graph.items():
            if k == "labels" or not isinstance(v, list):
                continue
            data = [_as_float(x) for x in v[: len(labels)]]
            if len(data) < len(labels):
                data += [None] * (len(labels) - len(data))
            series.append({"name": _humanize(k), "data": data[: len(labels)]})
    if not series:
        return None
    cats, series = _top_n_with_other(labels, series, MAX_CHART_CATEGORIES)
    chart_type = _pick_chart_type(query, cats, series, hint)
    if chart_type in PART_TO_WHOLE and (len(series) != 1 or len(cats) > MAX_PIE_SLICES):
        chart_type = "bar"  # apply_chart_hint re-shapes it into a real part-to-whole chart
    return {
        "chart_type": chart_type,
        "title": " vs ".join(s["name"] for s in series) if len(series) <= 3 else "Trend",
        "x_label": "Period",
        "y_label": "AED",
        "categories": cats,
        "series": series,
    }


def _chart_from_rows(
    rows: List[Dict[str, Any]],
    query: str,
    hint: Optional[str],
) -> Optional[Dict[str, Any]]:
    if not rows or not isinstance(rows[0], dict):
        return None
    columns = list(rows[0].keys())
    label_key = _pick_label_key(columns)
    numeric_keys = _same_unit(_prefer_queried(_pick_numeric_keys(columns, rows, label_key), query))
    if not label_key or not numeric_keys:
        return None
    numeric_keys = _statement_keys(columns, query) or numeric_keys

    samples = [str(r.get(label_key) or "") for r in rows[:8]]
    # Substring month checks ("mar" in "Marketing") used to flag plain
    # categories as a time axis; only real date values count now.
    timeish = _looks_date_label(label_key or "category", samples)

    explicit_limit = _extract_explicit_count(query)
    working_rows = list(rows)

    if not timeish:
        primary_key = numeric_keys[0]
        is_ascending = extract_direction_from_text(query)
        working_rows.sort(
            key=lambda r: float(_as_float(r.get(primary_key)) or 0.0),
            reverse=not is_ascending,
        )
        if explicit_limit is not None:
            working_rows = working_rows[:explicit_limit]

    categories = [str(r.get(label_key) or "-") for r in working_rows]
    series = []
    for nk in numeric_keys:
        series.append({
            "name": _humanize(nk),
            "data": [_as_float(r.get(nk)) for r in working_rows],
        })

    # Part-to-whole charts fold their tail in apply_chart_hint, which also
    # tells the reader how many categories went into "Other".
    if explicit_limit is None and hint not in PART_TO_WHOLE and len(categories) > MAX_CHART_CATEGORIES:
        categories, series = _top_n_with_other(categories, series, MAX_CHART_CATEGORIES)

    chart_type = _pick_chart_type(query, categories, series, hint)
    if chart_type in PART_TO_WHOLE and (len(series) != 1 or len(categories) > MAX_PIE_SLICES):
        chart_type = "bar"  # apply_chart_hint re-shapes it into a real part-to-whole chart
    names = [_humanize(k) for k in numeric_keys]
    # The title names every measure plotted ("VAT Amount and Net Sales by Month").
    measure = names[0] if len(names) == 1 else (" and ".join(names) if len(names) == 2 else f"{names[0]} and Others")
    # "customer_name" names a customer: the axis reads "Customer", not "Customer Name".
    dimension = _humanize(re.sub(r"[_\s]+(?:name|label|title)$", "", label_key, flags=re.IGNORECASE))
    chart = {
        "chart_type": chart_type,
        "title": f"{measure} by {dimension}",
        "x_label": dimension,
        "y_label": "Count" if _is_count_key(numeric_keys[0]) else "%" if _is_percent_key(numeric_keys[0]) else "AED",
        "categories": categories,
        "series": series,
    }
    # "Top 5 customers": the data is five names out of many, so a share of
    # their sum is a share of the five, not of all revenue.
    if explicit_limit is not None and not timeish:
        chart["ranked_subset"] = len(categories)
    return chart


def _table_from_data(
    data: Any,
    max_rows: int,
    max_cols: Optional[int],
    query: str = "",
) -> Optional[Dict[str, Any]]:
    unwrapped = _unwrap_list(data)
    if isinstance(unwrapped, dict) and any(
        k in unwrapped
        for k in ("category", "category_name", "account_name", "contact_name", "customer", "vendor", "name", "month", "date", "status", "item")
    ):
        unwrapped = [unwrapped]
    if not isinstance(unwrapped, list) or not unwrapped:
        return None

    if isinstance(unwrapped[0], dict):
        cols = list(unwrapped[0].keys())
        lk = _pick_label_key(cols)
        samples = [str(r.get(lk) or "") for r in unwrapped[:8]]
        timeish = _looks_date_label(lk or "", samples)
        if not timeish:
            nks = _pick_numeric_keys(cols, unwrapped, lk)
            if nks:
                is_asc = extract_direction_from_text(query)
                unwrapped = sorted(
                    unwrapped,
                    key=lambda r: float(_as_float(r.get(nks[0])) or 0.0),
                    reverse=not is_asc,
                )

    explicit_limit = _extract_explicit_count(query)
    effective_max = min(max_rows, explicit_limit) if explicit_limit else max_rows
    block = render_table_block(unwrapped, max_rows=effective_max)
    if block.get("type") != "table" or not block.get("rows"):
        return None
    columns = list(block.get("columns") or [])
    if max_cols is not None:
        columns = columns[:max_cols]
        keys = {c["key"] for c in columns}
        rows = [{k: r.get(k) for k in keys} for r in block["rows"]]
    else:
        rows = block["rows"]
    return {
        "title": "Details",
        "columns": columns,
        "rows": rows,
        "total_rows": block.get("total_rows") or len(unwrapped),
        "truncated": bool(block.get("truncated")) or (max_cols is not None and len(block.get("columns") or []) > max_cols),
        "raw_rows": unwrapped[:XLSX_MAX_ROWS],
    }


#: The columns of a VAT 201 draft export (vat_return/form201.py rows), in the order of the return.
_FORM_COLUMNS = ("box", "label", "net", "vat", "status", "organization_id")


def _is_form_rows(data: Any) -> bool:
    """True for the rows of a VAT 201 draft: one row per box. A chart of them would add up boxes and totals, so the
    export is the table alone, in box order."""
    return (isinstance(data, list) and bool(data) and all(isinstance(r, dict) for r in data)
            and all({"box", "label", "status"} <= set(r) for r in data))


def build_report_spec(
    data: Any,
    query: str = "",
    *,
    org_name: Optional[str] = None,
    title: Optional[str] = None,
    chart_hint: Optional[str] = None,
    canvas_rows: int = CANVAS_MAX_ROWS,
    blocks: Optional[Sequence[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Canonical report dict consumed by the live canvas and every file generator.

    `blocks` are the formatter blocks already shown in chat; their charts are
    merged in before the requested chart type and colors are applied, so the
    chat card, canvas, and every file agree on the same charts.
    """
    notes: List[str] = []
    kpis: List[Dict[str, Any]] = []
    charts: List[Dict[str, Any]] = []
    tables: List[Dict[str, Any]] = []
    form = _is_form_rows(data)
    if form:
        data = [{k: r.get(k) for k in _FORM_COLUMNS if k in r} for r in data]
    period = _period_from(data) if isinstance(data, dict) else None
    entity = None
    currency = "AED"
    if isinstance(data, dict):
        entity = data.get("entity") or data.get("organisation") or data.get("organization")
        currency = data.get("currency") or "AED"

    if data is None or data == [] or data == {}:
        return {
            "title": title or _title_from(data, query),
            "subtitle": org_name or "",
            "entity": entity or org_name or "",
            "period": period,
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "currency": currency,
            "kpis": [],
            "charts": [],
            "tables": [],
            "notes": ["No records to present."],
            "insight": None,
        }

    if isinstance(data, dict):
        graph = _get_any(data, "graphData", "graph_data", "graphdata")
        if isinstance(graph, dict):
            chart = _chart_from_graph_data(graph, query, chart_hint)
            if chart:
                if len(chart.get("series") or []) >= 2 and chart_hint in (None, "bar"):
                    chart["chart_type"] = "bar"
                charts.append(chart)

        if _looks_like_financial_statement(data):
            fs_kpis, fs_charts, fs_tables, fs_note = _from_financial_statement(data, chart_hint=chart_hint)
            if fs_note:
                notes.append(fs_note)
            if fs_kpis:
                kpis = fs_kpis
            for ch in fs_charts:
                if ch not in charts:
                    charts.append(ch)
            tables.extend(fs_tables)
        if not kpis:
            kpis = _kpis_from_dict(data)

    if not tables:
        table = _table_from_data(data, max_rows=canvas_rows, max_cols=MAX_CANVAS_COLUMNS, query=query)
        if table:
            tables.append(table)
            if table["truncated"] and _extract_explicit_count(query) is None:
                notes.append(
                    f"Showing {len(table['rows'])} of {table['total_rows']} rows. "
                    "Download Excel for the full extract."
                )
            if form:  # the return's order: box, label, net, VAT, status
                rank = {k: i for i, k in enumerate(_FORM_COLUMNS)}
                table["columns"] = sorted(table["columns"], key=lambda c: rank.get(c.get("key"), len(rank)))
            if not charts and not form:
                chart = _chart_from_rows(table.get("raw_rows") or [], query, chart_hint)
                if chart:
                    charts.append(chart)

    if isinstance(data, dict) and not kpis and not tables and not charts:
        kpis = _kpis_from_dict(data)

    if isinstance(data, list) and data and not isinstance(data[0], dict) and not tables:
        tables.append({
            "title": "Values",
            "columns": [{"key": "value", "label": "Value", "align": "left"}],
            "rows": [{"value": str(v)} for v in data[:canvas_rows]],
            "total_rows": len(data),
            "truncated": len(data) > canvas_rows,
            "raw_rows": [{"value": v} for v in data[:XLSX_MAX_ROWS]],
        })

    if not charts and not form:
        fallback = _chart_from_kpis(kpis, chart_hint=chart_hint)
        if fallback:
            charts.append(fallback)

    spec = {
        "title": title or _title_from(data, query),
        "subtitle": org_name or "",
        "entity": (entity or org_name or ""),
        "period": period,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "currency": currency if isinstance(currency, str) else "AED",
        "kpis": kpis,
        "charts": charts,
        "tables": tables,
        "notes": notes,
        "insight": None,
    }
    if form:
        return spec  # the boxes of a return: no chart, whatever the hint
    merge_chart_blocks(spec, blocks)
    return apply_chart_hint(spec, chart_hint, query)


def spec_has_content(spec: Dict[str, Any]) -> bool:
    return bool(spec.get("kpis") or spec.get("charts") or spec.get("tables"))


def merge_chart_blocks(spec: Dict[str, Any], blocks: Optional[Sequence[Dict[str, Any]]] = None) -> Dict[str, Any]:
    """Fold formatter `chart` blocks into the spec so the canvas always has series data."""
    from_blocks: List[Dict[str, Any]] = []
    seen = set()
    for block in blocks or []:
        if not isinstance(block, dict) or block.get("type") != "chart":
            continue
        chart = _chart_from_block(block)
        if not chart:
            continue
        key = (tuple(chart.get("categories") or []), tuple(s.get("name") for s in (chart.get("series") or [])))
        if key in seen:
            continue
        seen.add(key)
        from_blocks.append(chart)
    rest = []
    for chart in spec.get("charts") or []:
        key = (tuple(chart.get("categories") or []), tuple(s.get("name") for s in (chart.get("series") or [])))
        if key in seen:
            continue
        seen.add(key)
        rest.append(chart)
    spec["charts"] = from_blocks + rest
    return spec


def _is_time_axis(categories: Sequence[Any]) -> bool:
    return _looks_date_label("category", [str(c) for c in list(categories)[:8]])


def _is_derived_series(name: Any) -> bool:
    """Net/profit/cash-flow series are computed from the others, so they are
    not a share of the same whole — slicing them in beside income and expense
    would double-count."""
    toks = set(re.split(r"[^a-z]+", str(name or "").lower())) - {""}
    if toks & {"profit", "cashflow", "margin", "balance"} or {"cash", "flow"} <= toks:
        return True
    # "Net" alone, or net income/profit, is a result; "Net Sales" is a real part.
    return "net" in toks and (toks == {"net"} or bool(toks & {"income", "result"}))


def _pick_series_for_query(series: List[Dict[str, Any]], query: str) -> Dict[str, Any]:
    words = set(re.findall(r"[a-z]+", (query or "").lower()))
    for s in series:
        if set(re.split(r"[^a-z]+", str(s.get("name") or "").lower())) & words:
            return s
    return series[0]


def _to_bar(chart: Dict[str, Any], requested: str, reason: str) -> tuple[Dict[str, Any], str]:
    chart["chart_type"] = "bar"
    chart["downgrade_reason"] = reason
    return chart, f"A {requested} chart was requested, but {reason} It is shown as a bar chart instead."


def _as_part_to_whole(chart: Dict[str, Any], hint: str, query: str) -> tuple[Dict[str, Any], List[str]]:
    """Reshape `chart` into a valid pie/donut, or fall back to bar with a reason.

    Never silent: every reshape that changes what is plotted adds a note.
    """
    notes: List[str] = []
    cats = list(chart.get("categories") or [])
    series = [s for s in (chart.get("series") or []) if isinstance(s, dict)]
    if not cats or not series:
        return chart, notes

    if len(series) > 1 and _is_time_axis(cats):
        # "Pie of income vs expense" over months: slice the period totals of
        # each measure, not the months.
        parts = [s for s in series if not _is_derived_series(s.get("name"))]
        dropped = [str(s.get("name")) for s in series if s not in parts]
        if len(parts) >= 2:
            cats = [str(s.get("name") or "Value") for s in parts]
            totals = []
            for s in parts:
                vals = [float(v) for v in (s.get("data") or []) if v is not None]
                totals.append(round(sum(vals), 2) if vals else None)
            series = [{"name": "Total", "data": totals}]
            chart["title"] = f"Share of total — {' vs '.join(cats)}"
            if dropped:
                notes.append(
                    f"The {hint} chart compares period totals; {', '.join(dropped)} is left out "
                    "because it is derived from the other figures."
                )
    if len(series) > 1:
        chosen = _pick_series_for_query(series, query)
        others = [str(s.get("name")) for s in series if s is not chosen]
        notes.append(
            f"The {hint} chart shows {chosen.get('name')} only; "
            f"{', '.join(others)} {'is' if len(others) == 1 else 'are'} in the table."
        )
        series = [chosen]

    name = series[0].get("name") or "Value"
    pairs = [(str(c), float(v)) for c, v in zip(cats, series[0].get("data") or []) if v is not None]
    if any(v < 0 for _, v in pairs):
        negatives = [c for c, v in pairs if v < 0][:3]
        chart, note = _to_bar(chart, hint, f"{name} has negative values ({', '.join(negatives)}), and a slice cannot be negative.")
        return chart, notes + [note]
    pairs = [(c, v) for c, v in pairs if v > 0]
    if not pairs:
        chart, note = _to_bar(chart, hint, "no category has a value above zero.")
        return chart, notes + [note]

    other = sum(v for c, v in pairs if c.strip().lower() == "other")
    pairs = sorted((p for p in pairs if p[0].strip().lower() != "other"), key=lambda p: p[1], reverse=True)
    limit = MAX_PIE_SLICES - 1
    if len(pairs) + (1 if other else 0) > MAX_PIE_SLICES:
        folded = pairs[limit:]
        other += sum(v for _, v in folded)
        pairs = pairs[:limit]
        notes.append(f"The smallest {len(folded)} categories are grouped into Other.")
    if other:
        pairs.append(("Other", round(other, 2)))

    chart.update({
        "chart_type": hint,
        "categories": [c for c, _ in pairs],
        "series": [{"name": name, "data": [v for _, v in pairs]}],
        "x_label": "",
        "y_label": "",
    })
    chart.pop("downgrade_reason", None)
    return chart, notes


def _as_stacked(chart: Dict[str, Any], query: str) -> tuple[Dict[str, Any], List[str]]:
    """Stacked bars show parts of one whole per category, so the parts must be
    independent (no derived net/cash-flow series) and not negative."""
    series = [s for s in chart.get("series") or [] if isinstance(s, dict)]
    parts = [s for s in series if not _is_derived_series(s.get("name"))]
    dropped = [str(s.get("name")) for s in series if s not in parts]
    if len(parts) < 2:
        chart, note = _to_bar(chart, "stacked", "it needs two or more parts to stack.")
        return chart, [note]
    if theme.is_opposing([str(s.get("name")) for s in parts]):
        chart, note = _to_bar(
            chart, "stacked",
            "revenue and expenses are two sides of the result, not parts of one total, so a stacked height would mean nothing.",
        )
        return chart, [note.replace("shown as a bar chart", "shown side by side")]
    if any(v is not None and v < 0 for s in parts for v in s.get("data") or []):
        chart, note = _to_bar(chart, "stacked", "some parts are negative, and negative parts cannot be stacked.")
        return chart, [note]
    chart.update({"chart_type": "stacked_bar", "series": parts})
    notes = []
    if dropped:
        notes.append(
            f"The stacked chart leaves out {', '.join(dropped)} because it is derived from the other parts."
        )
    return chart, notes


def _apply_type(chart: Dict[str, Any], hint: str, query: str) -> tuple[Dict[str, Any], List[str]]:
    chart = dict(chart)
    chart["requested_type"] = hint
    if chart.get("chart_type") == "waterfall":
        return chart, []  # a bridge keeps its form; other requests apply to the other charts
    if hint in PART_TO_WHOLE:
        return _as_part_to_whole(chart, hint, query)
    if hint == "stacked_bar":
        return _as_stacked(chart, query)
    if hint == "waterfall":
        chart, note = _to_bar(
            chart, "waterfall",
            "a waterfall needs a starting total, the steps between, and an ending total, which this data does not have.",
        )
        return chart, [note]
    if hint in ("line", "area") and len(chart.get("categories") or []) < 2:
        chart, note = _to_bar(chart, hint, "there is only one data point, so there is no line to draw.")
        return chart, [note]
    chart["chart_type"] = hint
    return chart, []


#: Words that ask for a share of a whole rather than a ranking.
_SHARE_WORDS = re.compile(
    r"\b(?:share|breakdown|composition|split|distribution|mix|proportion|percentage of|% of)\b", re.IGNORECASE,
)
#: Label length past which vertical bars need rotated, hard-to-read labels.
_LONG_LABEL = 14


def _auto_type(chart: Dict[str, Any], query: str) -> Dict[str, Any]:
    """Pick the form from the data's job when the user did not name one.

    * share of a whole ("breakdown", "split", "mix"): donut, when every value
      is positive and it can be shown in 8 slices or fewer;
    * ranking of many or long-named categories: horizontal bars, largest on top;
    * everything else keeps the builder's form (line for one trend, grouped
      bars for a few periods, bars for a short ranking).
    """
    if chart.get("chart_type") not in ("bar", None):
        return chart
    cats = [str(c) for c in chart.get("categories") or []]
    series = chart.get("series") or []
    if not cats or _is_time_axis(cats):
        return chart
    if _SHARE_WORDS.search(query or "") and len(series) == 1:
        vals = [v for v in series[0].get("data") or [] if v is not None]
        if vals and all(v >= 0 for v in vals) and any(v > 0 for v in vals):
            shaped, notes = _as_part_to_whole(dict(chart), "donut", query)
            if shaped.get("chart_type") == "donut":
                shaped["auto_notes"] = notes
                return shaped
    if len(cats) >= 6 or max(len(c) for c in cats) > _LONG_LABEL:
        return dict(chart, chart_type="hbar")
    return chart


def apply_chart_hint(spec: Dict[str, Any], hint: Optional[str], query: str = "") -> Dict[str, Any]:
    """Final say on chart type and color, after every chart source is merged.

    The chart type the user named is applied to the primary (first) chart,
    whatever builder produced it; a "waterfall" request first brings an
    existing bridge chart to the front. When the data cannot honestly take
    the requested form, the chart falls back to bar and the reason is added to
    `notes` — never a silent swap. With no request, `_auto_type` picks the
    form from the data. Colors are then resolved once, here, for every chart.
    """
    charts = list(spec.get("charts") or [])
    notes = list(spec.get("notes") or [])
    if hint == "waterfall":
        bridge = next((i for i, c in enumerate(charts) if c.get("chart_type") == "waterfall"), None)
        if bridge:
            charts.insert(0, charts.pop(bridge))
    if hint and charts:
        chart, extra = _apply_type(charts[0], hint, query)
        charts[0] = chart
        notes += extra
    else:
        # No named form: choose it from the data.
        for i, chart in enumerate(charts):
            chosen = _auto_type(chart, query)
            notes += chosen.pop("auto_notes", [])
            charts[i] = chosen
    spec["notes"] = notes
    spec["charts"] = [theme.resolve_chart_colors(dict(c)) for c in charts]
    return spec
