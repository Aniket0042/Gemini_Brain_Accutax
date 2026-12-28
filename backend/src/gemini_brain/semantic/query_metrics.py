"""
query_metrics.py — The agent's only path to figures.

The model names a view, measures, groupings, filters and a period. This module
checks every name against the Cube catalog, adds the organization grouping and
the date range, and runs one Cube query. Tenant scope comes from the request,
never from the model.

Phase 2 wires this into the agent loop. A ToolInputError goes back to the
model as the tool result so it can correct itself; a CubeError goes to the
user as "figures are temporarily unavailable" and never as an empty answer.
"""
from __future__ import annotations

import datetime as dt
import re
from decimal import Decimal
from typing import Any, Dict, List, Optional, Sequence

from gemini_brain.config.settings import settings
from gemini_brain.semantic import cube_client, empty_filters, periods
from gemini_brain.semantic.catalog import AUTO_DIMENSIONS, Catalog, ToolInputError, View, get_catalog

OPERATORS = ("equals", "notEquals", "gt", "gte", "lt", "lte", "contains", "notContains",
             "set", "notSet", "inDateRange", "beforeDate", "afterDate")
MAX_MEASURES, MAX_GROUP_BY, MAX_FILTERS, MAX_LIMIT, DEFAULT_LIMIT = 6, 3, 5, 100, 50
#: A trend returns one row per organization and time bucket, so it may return more rows.
GRANULARITIES, MAX_SERIES_LIMIT = ("week", "month", "quarter", "year"), 300
MAX_FILTER_VALUES = 20
BEGINNING_OF_TIME = "1900-01-01"
CURRENCY_NOTE = ("Figures are per organization, in that organization's currency. "
                 "Never add amounts across currencies.")
MARGIN_NOTE = ("Organizations with no revenue in the period have no margin, "
               "so a margin filter does not list them.")


COST_OF_SALES_NOTE = ("Rows tagged posting=normal are sales invoices posting to a Cost of Sales account: that is the "
                      "normal perpetual-inventory entry (cost of the goods sold, taken out of inventory when the sale "
                      "is booked). They are not an error. Never call them unusual, inflated or something to review, "
                      "and leave them out of any total of postings from the wrong documents.")
_COST_OF_SALES = re.compile(r"cost of (sales|goods)|\bcogs\b", re.IGNORECASE)


NEGATIVE_EXPENSE_NOTE = ("A negative expense figure ({lines}) is a net gain, not a cost: the books credited more than "
                         "they charged on that line. In a table, label the line \"Non-operating expenses (net gain)\" "
                         "and show the figure with its minus sign, as in the books. In text, call it a net gain. "
                         "Never show it as a plain expense. Give no reason for it (such as FX gain or a refund) "
                         "unless a row says so.")


def negative_expense_note(rows: List[Dict[str, Any]]) -> Optional[str]:
    """A note when an expense measure is negative, so the answer keeps the sign (a net gain), as the P&L line must."""
    lines = []
    for r in rows:
        for key, value in r.items():
            if "expense" not in str(key).lower():
                continue
            try:
                amount = Decimal(str(value).replace(",", ""))
            except Exception:
                continue
            if amount < 0:
                lines.append(f"{str(key).rsplit('.', 1)[-1].replace('_', ' ')} {value}")
    return NEGATIVE_EXPENSE_NOTE.format(lines=", ".join(dict.fromkeys(lines))) if lines else None


_NAME_MEMBERS = ("customer_name", "vendor_name", "counterparty_name")


def empty_name_note(query: Dict[str, Any], row_count: int) -> Optional[str]:
    """A note for a customer or supplier name that matched nothing, so the model never reads "no rows" as "all paid".

    The model once answered "no outstanding invoices for Zenith Polymers LLC, all invoices have been paid" for a
    customer that does not exist. Empty rows mean no record matched that name: not that nothing is owed.
    """
    if row_count:
        return None
    hits = [(str(f.get("member", "")), str(v)) for f in query.get("filters") or []
            if str(f.get("member", "")).endswith(_NAME_MEMBERS) and f.get("operator") in ("equals", "contains")
            for v in f.get("values") or []]
    if not hits:
        return None
    names = ", ".join(repr(v) for _, v in hits)
    members = [m for m, _ in hits]
    if all(m.endswith("customer_name") for m in members):
        side, other = "customers", "suppliers (bills, payables)"
    elif all(m.endswith("vendor_name") for m in members):
        side, other = "suppliers", "customers (invoices, receivables)"
    else:
        side, other = "this list", "the other side (customers or suppliers)"
    return (f"No record matched the name {names} among {side}. The name may belong to the other side, so search "
            f"{other} for it too before you answer. Only when both searches find nothing, say that no customer or "
            "supplier with that name was found and ask the person to check the spelling. Never say that invoices "
            "are paid or that nothing is owed because a search was empty.")


LEDGER_TOTAL_NOTE = ("Each row is a total over many journal entries, never one entry. For the largest single entry, call "
                     "list_documents type journal_lines with the account filter, order by amount and limit 1, then "
                     "again filtered on that ledger.journal_id for all its lines. Equal total debits and credits do "
                     "not prove that every entry balances: to find unbalanced entries, group by ledger.journal_id "
                     "and filter ledger.net_movement notEquals 0.")
ONE_SOURCE_NOTE = ("These figures cover only entries of the source_type you filtered on, a part of the ledger. "
                   "\"Journal entries\" means entries from every source: unless the person asked for one source (such as "
                   "manual entries), call again without the source_type filter.")
_ENTRY_MEMBERS = ("ledger.journal_id", "ledger.journal_number")


def one_source(filters: Any) -> bool:
    """True when a ledger lookup is limited to entries of some sources, such as those typed by hand (MANUAL)."""
    return any(isinstance(f, dict) and f.get("member") == "ledger.source_type" and f.get("operator") not in ("set", "notSet")
               for f in filters or [])


def _tag_normal_cost_of_sales(rows: List[Dict[str, Any]]) -> bool:
    """Mark ledger rows where a sales invoice (INCOME) posts to a Cost of Sales account (KAN-39). True if any."""
    found = False
    for r in rows:
        source = str(r.get("ledger.source_type") or "").upper()
        account = str(r.get("ledger.account_name") or "")
        if source == "INCOME" and _COST_OF_SALES.search(account):
            r["posting"] = "normal"
            found = True
    return found


def run(params: Dict[str, Any], *, organization_ids: Sequence[int], subject: str, deadline: float) -> Dict[str, Any]:
    catalog = get_catalog(organization_ids, subject, deadline)
    query, view, period_note = build_query(params, catalog)
    result = cube_client.load(query, organization_ids=organization_ids, subject=subject, deadline=deadline)
    notes = [period_note, CURRENCY_NOTE]
    if any(f["member"].endswith("_margin_pct") for f in query.get("filters") or []):
        notes.append(MARGIN_NOTE)
    if len(result.rows) >= query["limit"]:
        notes.append(f"Only the first {query['limit']} rows are returned; there may be more. "
                     "Ask for fewer organizations or a shorter period rather than paging.")
        if query.get("dimensions"):
            notes.append(f"These {len(result.rows)} rows are not the whole list, so their sum is not the total. "
                         "Never add them up and call it a total. For the total of all rows, make another "
                         "query_metrics call with the same view, measure and period, no group_by and no limit.")
    rows = [{k: cell_text(v) for k, v in r.items()} for r in result.rows]
    if view.name == "ledger" and _tag_normal_cost_of_sales(rows):
        notes.append(COST_OF_SALES_NOTE)
    if view.name == "ledger" and rows and not any(m in query["dimensions"] for m in _ENTRY_MEMBERS):
        notes.append(LEDGER_TOTAL_NOTE)
    if one_source(query.get("filters")):
        notes.append(ONE_SOURCE_NOTE)
    negative = negative_expense_note(rows)
    if negative:
        notes.append(negative)
    missing = empty_name_note(query, len(rows))
    if missing:
        notes.append(missing)
    out = {
        "view": view.name,
        "rows": rows,
        "row_count": len(result.rows),
        "data_as_of": result.last_refresh_time,
        "notes": notes,
    }
    if not rows:
        note, mistake = empty_filters.explain(query, view, organization_ids=organization_ids, subject=subject,
                                              deadline=deadline)
        if note:
            notes.append(note)
        if mistake:
            out["filter_mistake"] = mistake
    out.update(summarize(result.rows, query, view, params.get("granularity")))
    return out


def decimal_text(value: Decimal) -> str:
    """A Decimal as plain digits. Postgres returns an average of exactly 0 as 0E-20; str() keeps that form."""
    text = str(value)
    if "E" not in text and "e" not in text:
        return text
    text = format(value, "f")
    return (text.rstrip("0").rstrip(".") if "." in text else text) or "0"


# A number with 9 or more digits after the point: a double-precision sum such as "448203.20999999985".
_FLOAT_NOISE = re.compile(r"^-?\d+\.\d{9,}$")


def float_text(value: Any) -> Any:
    """A binary-float cell without its rounding noise: 448203.20999999985 becomes "448203.21".
    12 significant digits keep every real amount and ratio, and drop only the noise past them."""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return value
    if number != number or number in (float("inf"), float("-inf")):
        return value
    return decimal_text(Decimal("%.12g" % number))


def cell_text(value: Any) -> Any:
    """A Cube cell for the model and for files: Decimals as plain digits, and a date-only timestamp
    ("2026-03-01T00:00:00.000") as its date, so tables and charts never show the time part."""
    if isinstance(value, Decimal):
        return decimal_text(value)
    if isinstance(value, float) or (isinstance(value, str) and _FLOAT_NOISE.match(value)):
        return float_text(value)
    if isinstance(value, str) and len(value) > 10 and value[10] == "T" and value[11:].startswith("00:00:00"):
        return value[:10]
    return value


def _additive(member: str) -> bool:
    """Amounts that may be added up; percentages, ratios and dates (first_bill_date) may not."""
    return not member.endswith(("_pct", "_ratio", "_date"))


def _margins(totals: Optional[Dict[str, Any]], view_name: str) -> Dict[str, str]:
    """Gross and net margin of a P&L total, in percent to two decimals, so the model copies them and never divides."""
    if not totals or view_name != "pnl":
        return {}
    revenue = _dec(totals.get("pnl.revenue"))
    if not revenue:
        return {}
    out: Dict[str, str] = {}
    for label, member in (("gross_margin_pct", "pnl.gross_profit"), ("net_margin_pct", "pnl.net_profit")):
        profit = _dec(totals.get(member))
        if profit is not None:
            out[label] = str((profit / revenue * 100).quantize(Decimal("0.01")))
    return out


def _dec(value: Any) -> Optional[Decimal]:
    try:
        return None if value is None else Decimal(str(value))
    except (ArithmeticError, ValueError):
        return None


PIVOT_MAX_PERIODS, PIVOT_MAX_ORGS, PIVOT_MAX_MEASURES = 12, 10, 2


def _pivot(rows: Sequence[Dict[str, Any]], view: View, granularity: str, measures: Sequence[str]) -> Optional[Dict[str, Any]]:
    """Periods as rows and one column per organization, built in code so the model copies it instead of composing it.

    Only for a trend over several organizations that fits on a screen (12 periods, 10 organizations, 2 measures).
    Columns are "Org <id>" (`columns` says which is which); `total` is each organization's sum, worked out here.
    """
    bucket = f"{view.time_dimension}.{granularity}"
    names: Dict[str, str] = {}
    cells: Dict[tuple, Dict[str, Decimal]] = {}
    periods: List[str] = []
    for r in rows:
        oid = str(r.get(f"{view.name}.organization_id") or "")
        period = str(r.get(bucket) or "")[:10]
        if not oid or not period:
            return None
        names[oid] = str(r.get(f"{view.name}.organization_name") or oid)
        if period not in periods:
            periods.append(period)
        for m in measures:
            value = _dec(r.get(m))
            if value is not None:
                cells.setdefault((period, oid), {})[m] = value
    if len(names) < 2 or len(names) > PIVOT_MAX_ORGS or len(periods) > PIVOT_MAX_PERIODS:
        return None
    periods.sort()
    org_ids = sorted(names, key=lambda o: int(o) if o.isdigit() else 0)
    label = (lambda o: f"Org {o}")
    out: Dict[str, Any] = {"columns": {label(o): names[o] for o in org_ids}, "measures": {}}
    for m in measures[:PIVOT_MAX_MEASURES]:
        table = [{"period": p[:7] if granularity == "month" else p,
                  **{label(o): (str(cells[(p, o)][m]) if m in cells.get((p, o), {}) else "no data") for o in org_ids}}
                 for p in periods]
        total = {"period": "Total", **{label(o): str(sum((cells[(p, o)][m] for p in periods if m in cells.get((p, o), {})),
                                                       Decimal(0))) for o in org_ids}}
        out["measures"][m] = {"rows": table, "total": total}
    return out


PIVOT_MAX_SINGLE_PERIODS = 24


def _single_org_table(rows: Sequence[Dict[str, Any]], view: View, granularity: str,
                      measures: Sequence[str]) -> Optional[Dict[str, Any]]:
    """One organization's trend with two or more measures: periods as rows, one column per measure, totals in code."""
    bucket = f"{view.time_dimension}.{granularity}"
    orgs = {str(r.get(f"{view.name}.organization_id") or "") for r in rows}
    if len(orgs) != 1 or "" in orgs or len(measures) < 2:
        return None
    by_period: Dict[str, Dict[str, Decimal]] = {}
    for r in rows:
        period = str(r.get(bucket) or "")[:10]
        if not period:
            return None
        for m in measures:
            value = _dec(r.get(m))
            if value is not None:
                by_period.setdefault(period, {})[m] = value
    if not by_period or len(by_period) > PIVOT_MAX_SINGLE_PERIODS:
        return None
    short = lambda m: m.split(".", 1)[-1]  # noqa: E731
    table = [{"period": p[:7] if granularity == "month" else p,
              **{short(m): (str(by_period[p][m]) if m in by_period[p] else "no data") for m in measures}}
             for p in sorted(by_period)]
    total = {"period": "Total", **{short(m): str(sum((by_period[p][m] for p in by_period if m in by_period[p]), Decimal(0)))
                                   for m in measures}}
    name = str(rows[0].get(f"{view.name}.organization_name") or next(iter(orgs)))
    return {"organization": name, "rows": table, "total": total}


def summarize(rows: Sequence[Dict[str, Any]], query: Dict[str, Any], view: View,
              granularity: Optional[str]) -> Dict[str, Any]:
    """Figures worked out in code so the model never adds up rows itself.

    - totals: each amount summed over all rows, only when every row has the same currency;
    - per_organization (trends only): each amount's total, best and worst period per organization.
    """
    measures = [m for m in query["measures"] if _additive(m)]
    # A capped result is missing rows, so any sum of it would be wrong.
    if not rows or not measures or len(rows) >= query.get("limit", len(rows) + 1):
        return {}
    out: Dict[str, Any] = {}
    currencies = {r.get(f"{view.name}.currency") for r in rows}
    if len(currencies) == 1 and None not in currencies:
        out["totals"] = {
            "currency": next(iter(currencies)),
            **{m: str(sum((_dec(r.get(m)) or Decimal(0)) for r in rows)) for m in measures},
        }
    margins = _margins(out.get("totals"), view.name)
    if margins:
        out["margins"] = margins
    if not granularity and len(rows) > 1:
        # "34 suppliers owe us" from 35 rows, one of them 0: give that count so the model never works it out.
        nonzero = {m: sum(1 for r in rows if (_dec(r.get(m)) or Decimal(0)) != 0) for m in measures}
        nonzero = {m: n for m, n in nonzero.items() if n < len(rows)}
        if nonzero:
            out["rows_not_zero"] = nonzero
    if granularity and view.time_dimension:
        bucket = f"{view.time_dimension}.{granularity}"
        per_org: Dict[str, Dict[str, Any]] = {}
        for r in rows:
            org = str(r.get(f"{view.name}.organization_name") or r.get(f"{view.name}.organization_id"))
            period = str(r.get(bucket) or "")[:10]
            for m in measures:
                value = _dec(r.get(m))
                if value is None:
                    continue
                s = per_org.setdefault(org, {}).setdefault(m, {"total": Decimal(0), "periods_with_data": 0,
                                                               "best": None, "worst": None})
                s["total"] += value
                s["periods_with_data"] += 1
                if s["best"] is None or value > s["best"][1]:
                    s["best"] = (period, value)
                if s["worst"] is None or value < s["worst"][1]:
                    s["worst"] = (period, value)
        out["per_organization"] = {
            org: {m: {"total": str(s["total"]), "periods_with_data": s["periods_with_data"],
                      "best_period": s["best"][0], "best": str(s["best"][1]),
                      "worst_period": s["worst"][0], "worst": str(s["worst"][1])}
                  for m, s in by_measure.items()}
            for org, by_measure in per_org.items()
        }
        table = _pivot(rows, view, granularity, measures) or _single_org_table(rows, view, granularity, measures)
        if table:
            out["pivot"] = table
    return out


def build_query(params: Dict[str, Any], catalog: Catalog) -> tuple[Dict[str, Any], View, str]:
    """The Cube query for a tool call, its view, and the period it covers. Raises ToolInputError."""
    if not isinstance(params, dict):
        raise ToolInputError("Tool input must be an object")
    view = catalog.view(params.get("view"))
    measures = _pick(params.get("measures"), view.measures, "measure", 1, MAX_MEASURES)
    group_by = _pick(params.get("group_by") or [], view.dimensions, "dimension", 0, MAX_GROUP_BY)
    filters = _filters(params.get("filters") or [], view)

    dims = [f"{view.name}.{d}" for d in AUTO_DIMENSIONS] + list(view.always_group_by)
    dims += [d for d in group_by if d not in dims]
    series = bool(params.get("granularity"))
    query: Dict[str, Any] = {"measures": measures, "dimensions": dims, "filters": filters,
                             "limit": _limit(params.get("limit") or (MAX_SERIES_LIMIT if series else DEFAULT_LIMIT),
                                             MAX_SERIES_LIMIT if series else MAX_LIMIT)}
    period_note = _apply_time(query, view, params)

    order = params.get("order") or {}
    if order:
        member = order.get("member") if isinstance(order, dict) else None
        if member not in measures and member not in dims:
            raise ToolInputError("order.member must be one of the chosen measures or group_by members")
        query["order"] = {member: "asc" if order.get("direction") == "asc" else "desc"}
    return query, view, period_note


def _pick(names: Any, allowed: Dict[str, str], kind: str, lo: int, hi: int) -> List[str]:
    if isinstance(names, str):  # some models send one name without the list around it
        names = [names]
    if not isinstance(names, list):
        raise ToolInputError(f"{kind}s must be a list")
    names = list(dict.fromkeys(str(n) for n in names))
    if not lo <= len(names) <= hi:
        raise ToolInputError(f"Give between {lo} and {hi} {kind}s")
    unknown = [n for n in names if n not in allowed]
    if unknown:
        raise ToolInputError(f"Unknown {kind}(s) {unknown}. Allowed: {sorted(allowed)}")
    return names


_TRUE_WORDS, _FALSE_WORDS = {"true", "yes", "y", "1"}, {"false", "no", "n", "0"}


def _yes_no_values(description: Optional[str], op: str, values: List[str]) -> List[str]:
    """Flag dimensions hold the strings 'yes' and 'no' (their description starts "yes when ...").

    Models often send true/false, which matches no row and reads as "none found". Map them here;
    any other value (for example 'No due date') is left alone.
    """
    if op not in ("equals", "notEquals") or not description or not description.lstrip().lower().startswith("yes when"):
        return values
    return ["yes" if v.strip().lower() in _TRUE_WORDS else "no" if v.strip().lower() in _FALSE_WORDS else v
            for v in values]


def _filters(raw: Any, view: View) -> List[Dict[str, Any]]:
    if not isinstance(raw, list):
        raise ToolInputError("filters must be a list")
    if len(raw) > MAX_FILTERS:
        raise ToolInputError(f"At most {MAX_FILTERS} filters")
    out = []
    for f in raw:
        if not isinstance(f, dict):
            raise ToolInputError("Each filter must be an object")
        member, op = f.get("member"), f.get("operator")
        # Organization members are absent from view.dimensions, so scope cannot be filtered here.
        if member not in view.measures and member not in view.dimensions:
            raise ToolInputError(f"Unknown filter member {member!r}")
        if op not in OPERATORS:
            raise ToolInputError(f"Unsupported operator {op!r}. Use one of {list(OPERATORS)}")
        values = _yes_no_values(view.dimensions.get(member), op, [str(v) for v in (f.get("values") or [])])
        if len(values) > MAX_FILTER_VALUES:
            raise ToolInputError(f"At most {MAX_FILTER_VALUES} values per filter")
        if op not in ("set", "notSet") and not values:
            raise ToolInputError(f"The filter on {member} needs values")
        out.append({"member": member, "operator": op, **({"values": values} if values else {})})
    return out


def _limit(value: Any, most: int = MAX_LIMIT) -> int:
    try:
        return max(1, min(int(value or DEFAULT_LIMIT), most))
    except (TypeError, ValueError):
        return DEFAULT_LIMIT


def _apply_time(query: Dict[str, Any], view: View, params: Dict[str, Any]) -> str:
    today = periods.today_in(settings.report_timezone)
    granularity = params.get("granularity")
    if granularity and (view.kind != "flow" or granularity not in GRANULARITIES):
        raise ToolInputError(f"granularity is one of {list(GRANULARITIES)} and applies to period views only")
    try:
        if view.kind == "flow":
            start, end = periods.resolve(params.get("period"), today)
            time_dimension = {"dimension": view.time_dimension, "dateRange": [start.isoformat(), end.isoformat()]}
            if granularity:
                time_dimension["granularity"] = granularity
            query["timeDimensions"] = [time_dimension]
            text = f"Period: {start.isoformat()} to {end.isoformat()}" + (f", by {granularity}." if granularity else ".")
            # An "all time" end such as 2100-12-31 is not a period still running: only a near end date warns.
            if today < end <= today + dt.timedelta(days=400):
                text += (f" WARNING: this period ends after today ({today.isoformat()}), so it is not complete. "
                         f"The figures include every posting dated up to {end.isoformat()}, also those dated after today, "
                         "and will change as more are booked. Say this in one line in your answer, and keep the "
                         "period end the person asked for: never cut it back to today, so the same question gives "
                         "the same figures every time.")
            return text
        if view.kind == "balance":
            as_of = periods.parse_date(params.get("as_of")) or today
            query["timeDimensions"] = [{"dimension": view.time_dimension,
                                        "dateRange": [BEGINNING_OF_TIME, as_of.isoformat()]}]
            return f"Balances as of {as_of.isoformat()}."
    except ValueError as e:
        raise ToolInputError(str(e)) from e
    if params.get("period") or params.get("as_of"):
        raise ToolInputError(
            f"{view.name} shows current status only and has no history by date. "
            "Ask without a period, or use balance_sheet for a past date."
        )
    return f"Current status on {today.isoformat()}."


def tool_spec(catalog: Catalog) -> Dict[str, Any]:
    """Bedrock Converse toolSpec, for reasoning/bedrock_client.converse_with_tools."""
    return {"toolSpec": {
        "name": "query_metrics",
        "description": (
            "Official financial figures for the organizations selected in this chat. Choose one view, "
            "its measures, optional group_by, filters (thresholds such as pnl.net_margin_pct gt 20 or "
            "pnl.net_profit lt 0) and a period. Results are always per organization. For the accounts behind "
            "a P&L line (each cost of goods sold account, each expense account), use view pnl with that measure, "
            "such as pnl.cost_of_sales, grouped by pnl.account_name.\n\n"
            + catalog.describe()
        ),
        "inputSchema": {"json": {
            "type": "object",
            "properties": {
                "view": {"type": "string", "enum": sorted(catalog.views)},
                "measures": {"type": "array", "items": {"type": "string"},
                             "minItems": 1, "maxItems": MAX_MEASURES},
                "group_by": {"type": "array", "items": {"type": "string"}, "maxItems": MAX_GROUP_BY},
                "filters": {"type": "array", "maxItems": MAX_FILTERS, "items": {
                    "type": "object",
                    "properties": {
                        "member": {"type": "string"},
                        "operator": {"type": "string", "enum": list(OPERATORS)},
                        "values": {"type": "array", "items": {"type": "string"}, "maxItems": MAX_FILTER_VALUES},
                    },
                    "required": ["member", "operator"],
                }},
                "period": {"type": "object", "properties": {
                    "preset": {"type": "string", "enum": list(periods.PRESETS),
                               "description": "last_30_days is 30 days, today included; last_month is the previous "
                                              "calendar month. They are never the same period."},
                    "start": {"type": "string", "description": "YYYY-MM-DD, with end, instead of a preset"},
                    "end": {"type": "string"},
                }},
                "as_of": {"type": "string", "description": "YYYY-MM-DD, balance_sheet only"},
                "granularity": {"type": "string", "enum": list(GRANULARITIES),
                                "description": "Split a period view into time buckets, for trends"},
                "order": {"type": "object", "properties": {
                    "member": {"type": "string"},
                    "direction": {"type": "string", "enum": ["asc", "desc"]},
                }},
                "limit": {"type": "integer", "minimum": 1, "maximum": MAX_LIMIT},
            },
            "required": ["view", "measures"],
        }},
    }}
