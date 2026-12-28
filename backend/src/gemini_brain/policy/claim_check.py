"""claim_check.py — does the answer's *kind* of figure fit the question?

The figure check (verifier.py) only proves a number exists somewhere in the retrieved data. It cannot tell that a
number was used for the wrong claim: a single bill of 61,476.73 is a real figure, but it is not "what we owe that
supplier". KAN-37: Fast mode ranked the three largest single bills as "top suppliers we owe" and the badge said
"8 figures verified".

This module adds deterministic checks at the level of the claim. No model is asked anything.
- A ranking of suppliers or customers must be built from per-supplier (or per-customer) totals; when the tools only
  returned individual documents, the answer is flagged (KAN-37/38).
- A question about the position now ("current cash") must be answered from a lookup made in this turn; an answer
  with no lookup repeated figures from earlier in the chat and is flagged (KAN-41).
- A question about the "last N days" must be answered for a window that ends today; an answer for another period,
  such as the previous calendar month, is flagged (KAN-38).
- "Not found" after a lookup with a filter the books do not use, and a "largest journal entry" read from a total over
  many entries, are flagged (KAN-242). The agent loop also asks the model to look again first.
"""
from __future__ import annotations

import json
import re
import datetime as dt
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, Iterable, List, Optional, Tuple

from gemini_brain.config.settings import settings
from gemini_brain.semantic import periods
from gemini_brain.semantic.query_metrics import one_source

#: "top 3 suppliers we owe", "biggest customers by balance", "who do we owe the most", "who owes us most".
_RANKING = re.compile(
    r"\b(?:top|biggest|largest|highest|main|major|most)\b[^.?!]{0,60}?"
    r"\b(?:suppliers?|vendors?|customers?|clients?|debtors?|creditors?)\b"
    r"|\bwho\s+(?:do\s+we\s+owe|owes\s+us)\b[^.?!]{0,30}\b(?:most|more|biggest|largest)\b"
    r"|\b(?:suppliers?|vendors?|customers?|clients?)\b[^.?!]{0,40}\b(?:we\s+owe|owe\s+us)\b[^.?!]{0,30}\b(?:most|top|biggest|largest)\b",
    re.IGNORECASE)

#: The dimensions that group a metric by counterparty.
_PARTY_DIMENSIONS = ("vendor_name", "customer_name", "supplier_name", "contact_name")


#: A question about the position now: the answer must come from a query made in this turn (KAN-41).
_POSITION_NOW = re.compile(
    r"\b(?:current(?:ly)?|right\s+now|as\s+of\s+today|today'?s|now)\b[^.?!]{0,60}?"
    r"\b(?:cash|bank|balances?|receivables?|payables?|owe[sd]?|owing|outstanding|stock|inventory)\b"
    r"|\b(?:cash|bank|balances?|receivables?|payables?|outstanding)\b[^.?!]{0,40}\b(?:now|today|currently|right\s+now)\b",
    re.IGNORECASE)


def is_party_ranking(question: str) -> bool:
    return bool(question and _RANKING.search(question))


def is_position_now(question: str) -> bool:
    return bool(question and _POSITION_NOW.search(question))


def _groups_by_party(entry: Dict[str, Any]) -> bool:
    tool_input = entry.get("input") if isinstance(entry.get("input"), dict) else {}
    group_by = tool_input.get("group_by")
    if isinstance(group_by, str):
        group_by = [group_by]
    return any(isinstance(g, str) and g.rsplit(".", 1)[-1] in _PARTY_DIMENSIONS for g in (group_by or []))


_NUMBER = re.compile(r"(?<![\w.])-?\d[\d,]*(?:\.\d+)?")


def _decimal(value: Any) -> Optional[Decimal]:
    try:
        text = str(value).replace(",", "").strip()
        return Decimal(text) if re.fullmatch(r"-?\d+(?:\.\d+)?", text) else None
    except (InvalidOperation, ValueError):
        return None


def _answer_numbers(answer: str) -> List[Decimal]:
    out = []
    for m in _NUMBER.findall(answer or ""):
        d = _decimal(m)
        if d is not None:
            out.append(d)
    return out


def _all_values(entries: Iterable[Dict[str, Any]], skip: Optional[Dict[str, Any]] = None) -> set:
    """Every number any tool result holds as a single cell or a computed total."""
    values = set()
    for e in entries:
        if e is skip or not isinstance(e.get("result"), dict):
            continue
        result = e["result"]
        for row in result.get("rows") or []:
            for cell in (row.values() if isinstance(row, dict) else []):
                d = _decimal(cell)
                if d is not None:
                    values.add(d.quantize(Decimal("0.01")))
        for cell in (result.get("totals") or {}).values():
            d = _decimal(cell)
            if d is not None:
                values.add(d.quantize(Decimal("0.01")))
    return values


def _is_capped_ranking(entry: Dict[str, Any]) -> bool:
    """A grouped query_metrics call that returned only its first rows (a top N), so its rows are not the whole."""
    if entry.get("tool") != "query_metrics" or not isinstance(entry.get("result"), dict):
        return False
    result, tool_input = entry["result"], entry.get("input") if isinstance(entry.get("input"), dict) else {}
    if not tool_input.get("group_by"):
        return False
    rows = result.get("rows") or []
    notes = " ".join(str(n) for n in result.get("notes") or [])
    return len(rows) >= 2 and ("not the whole list" in notes or "Only the first" in notes)


def _capped_total_issue(entries: List[Dict[str, Any]], answer: str) -> Optional[str]:
    """KAN-37/38: the answer states, as a figure, the sum of the rows of a top-N list, with no real total fetched."""
    shown = _answer_numbers(answer)
    if not shown:
        return None
    for entry in entries:
        if not _is_capped_ranking(entry):
            continue
        rows = [r for r in entry["result"].get("rows") or [] if isinstance(r, dict)]
        fetched = _all_values(entries, skip=entry)
        for key in {k for r in rows for k in r if not str(k).endswith(("_id", "_count", "_number"))}:
            cells = [_decimal(r.get(key)) for r in rows]
            if any(c is None for c in cells):
                continue
            total = sum(cells, Decimal(0)).quantize(Decimal("0.01"))
            own = {c.quantize(Decimal("0.01")) for c in cells}
            if total in fetched or total in own:
                continue
            if any(abs(n.quantize(Decimal("0.01")) - total) <= Decimal("0.02") for n in shown):
                return ("A total in this answer is only the sum of the %d rows listed, not the total of everything. "
                        "Ask for the total on its own to get the real figure." % len(rows))
    return None


_GAIN_WORDS = re.compile(r"\b(?:gain|gains|credit|credited|negative|income|reversal|refund|surplus)\b", re.I)


def _negative_expense_amounts(entries: List[Dict[str, Any]]) -> List[Decimal]:
    out: List[Decimal] = []
    for e in entries:
        result = e.get("result") if isinstance(e.get("result"), dict) else {}
        cells = [r for r in result.get("rows") or [] if isinstance(r, dict)]
        if isinstance(result.get("totals"), dict):
            cells.append(result["totals"])
        for row in cells:
            for key, value in row.items():
                d = _decimal(value)
                if "expense" in str(key).lower() and d is not None and d < 0:
                    out.append(-d)
    return out


def _sign_flip_issue(entries: List[Dict[str, Any]], answer: str) -> Optional[str]:
    """A negative expense (a net gain) written with its minus dropped, as a plain cost, with no word saying gain."""
    amounts = _negative_expense_amounts(entries)
    if not amounts or not answer:
        return None
    for amount in amounts:
        for m in _NUMBER.finditer(answer):
            shown = _decimal(m.group(0))
            if shown is None or shown.copy_abs().quantize(Decimal("0.01")) != amount.quantize(Decimal("0.01")):
                continue
            before = answer[max(0, m.start() - 3):m.start()]
            end = answer.find("\n", m.end())
            line = answer[answer.rfind("\n", 0, m.start()) + 1:len(answer) if end < 0 else end]
            if shown < 0 or re.search(r"[-−–(]\s*(?:AED\s*)?$", before) or _GAIN_WORDS.search(line):
                continue
            return ("An expense line is negative in the books (a net gain of %s), but the answer shows it as a plain "
                    "cost. Read it as a gain." % f"{amount:,.2f}")
    return None


#: Causes a model tends to invent for a figure. Flagged when the word is in the answer but nowhere in the data.
_REASONS = re.compile(r"\b(?:foreign\s+(?:exchange|currency)|fx|exchange\s+(?:rate|gains?|loss(?:es)?)|"
                      r"currency\s+(?:gains?|loss(?:es)?|fluctuations?)|one[- ]off|one[- ]time|"
                      r"timing\s+differences?|not\s+yet\s+(?:cleared|processed|presented)|uncleared|"
                      r"in\s+transit|outstanding\s+(?:cheques?|checks?|deposits?))\b", re.I)


def _unsupported_reason_issue(entries: List[Dict[str, Any]], answer: str) -> Optional[str]:
    """The answer gives a cause (such as an FX gain) that no tool result mentions."""
    found = {m.group(0).lower() for m in _REASONS.finditer(answer or "")}
    if not found:
        return None
    evidence = " ".join(json.dumps(e.get("result"), default=str) for e in entries).lower()
    missing = sorted(w for w in found if re.sub(r"\s+", " ", w) not in re.sub(r"\s+", " ", evidence))
    if not missing:
        return None
    return ("The answer gives a reason (%s) that the books data does not show. Treat that part as a guess."
            % ", ".join(repr(w) for w in missing[:2]))


_COMPANY = re.compile(
    r"\b((?:[A-Z][\w&'.-]*\s+){1,5}(?:LLC|L\.L\.C\.?|FZ-?LLC|FZE|FZCO|Ltd\.?|Limited|Inc\.?|Co\.?|Corp\.?|Corporation|"
    r"Company|Trading|Group|Enterprises|Industries|Holdings))\b")
_NAME_FIELDS = ("customer_name", "vendor_name", "counterparty_name")


def _norm(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(name).lower()).strip()


def _wrong_name_issue(question: str, entries: List[Dict[str, Any]]) -> Optional[str]:
    """KAN-38: the question names a customer or supplier, but every lookup in the turn was for a different name."""
    asked = [m.group(1) for m in _COMPANY.finditer(question or "")]
    if not asked:
        return None
    searched: List[str] = []
    for e in entries:
        tool_input = e.get("input") if isinstance(e.get("input"), dict) else {}
        for f in tool_input.get("filters") or []:
            if isinstance(f, dict) and str(f.get("member", "")).endswith(_NAME_FIELDS):
                searched += [str(v) for v in f.get("values") or []]
    if not searched:
        return None
    wanted = [_norm(a) for a in asked]
    for s in searched:
        sn = _norm(s)
        if any(w in sn or sn in w for w in wanted if w and sn):
            return None
    return "You asked about %s, but the figures come from a search for %s." % (
        " and ".join(repr(a) for a in asked[:2]), " and ".join(repr(s) for s in searched[:2]))


#: "last 30 days", "past 2 weeks". Months and quarters are left out: they often mean calendar months.
_ROLLING = re.compile(r"\b(?:last|past|previous)\s+(\d{1,3})\s*[- ]?(days?|weeks?)\b", re.I)
#: The tools whose figures cover a period the model chose.
_PERIOD_TOOLS = ("query_metrics", "list_documents", "review_vat", "vat_return", "vat_201_draft")


#: The period query_metrics and list_documents say they used, also when the model gave none (year to date).
_PERIOD_NOTE = re.compile(r"Period: (\d{4}-\d{2}-\d{2}) to (\d{4}-\d{2}-\d{2})")


def _periods_used(entry: Dict[str, Any], today: dt.date) -> List[Tuple[dt.date, dt.date]]:
    """The periods a tool's figures cover: from its result, else from its input. Empty for a current-status view."""
    if entry.get("tool") not in _PERIOD_TOOLS:
        return []
    result = entry.get("result") if isinstance(entry.get("result"), dict) else {}
    noted = _PERIOD_NOTE.search(" ".join(str(n) for n in result.get("notes") or []))
    if noted:
        found = [{"start": noted.group(1), "end": noted.group(2)}]
    else:
        orgs = result.get("organizations")
        found = [o.get("period") for o in (orgs if isinstance(orgs, list) else []) if isinstance(o, dict)]
        found.append(result.get("period"))
        found = [p for p in found if isinstance(p, dict)]
        if not found and isinstance(entry.get("input"), dict):
            found = [entry["input"].get("period")]
    out = []
    for period in found:
        try:
            if isinstance(period, dict) and period:
                out.append(periods.resolve(period, today))
        except ValueError:
            continue
    return out


def _rolling_window_issue(question: str, entries: List[Dict[str, Any]], today: dt.date) -> Optional[str]:
    """KAN-38: "last 30 days" answered with 1-30 November. Fine when any call used the window asked, or a period that
    meets its first day (the days before it, for a comparison or "not since"). One day of slack at each end."""
    asked = {int(m.group(1)) * (7 if m.group(2).lower().startswith("week") else 1)
             for m in _ROLLING.finditer(question or "")}
    used = [p for e in entries for p in _periods_used(e, today)]
    if not asked or not used:
        return None

    def near(a: dt.date, b: dt.date) -> bool:
        return abs((a - b).days) <= 1

    for days in asked:
        start, end = periods.last_days(days, today)
        if any((near(s, start) and near(e, end)) or near(e, start) for s, e in used):
            return None
    days = max(asked)
    start, end = periods.last_days(days, today)
    return ("You asked about the last %d days (%s to %s), but the figures cover %s to %s."
            % (days, start.isoformat(), end.isoformat(), used[0][0].isoformat(), used[0][1].isoformat()))


#: "the journal entry with the largest COGS debit", "our biggest manual journal entry". Not "largest number of entries".
_LARGEST_ENTRY = re.compile(
    r"\bjournal\s+(?:entry|entries)\s+(?:with|having|that\s+ha(?:s|ve))\s+(?:the\s+)?(?:largest|biggest|highest)\b"
    r"(?!\s+(?:number|count))"
    r"|\b(?:largest|biggest|highest)\s+(?:(?!number\b|count\b|by\b|with\b|account|month)[\w&-]+\s+){0,4}?journal\s+(?:entry|entries)\b",
    re.IGNORECASE)
_ENTRY_MEMBERS = ("ledger.journal_id", "ledger.journal_number")


def _rows_of(entry: Dict[str, Any]) -> List[Any]:
    result = entry.get("result") if isinstance(entry.get("result"), dict) else {}
    return result.get("rows") or []


def _input_of(entry: Dict[str, Any]) -> Dict[str, Any]:
    return entry["input"] if isinstance(entry.get("input"), dict) else {}


def _filter_mistakes(entries: List[Dict[str, Any]]) -> List[str]:
    """Filters that matched nothing because the value is wrong, with no detail lookup afterwards that found rows."""
    out: List[str] = []
    for i, e in enumerate(entries):
        mistake = e["result"].get("filter_mistake") if isinstance(e.get("result"), dict) else None
        if mistake and not any(_rows_of(later) and (later.get("tool") == "list_documents" or _input_of(later).get("group_by"))
                               for later in entries[i + 1:]):
            out.append(str(mistake))
    return list(dict.fromkeys(out))


def _entry_from_total(question: str, entries: List[Dict[str, Any]]) -> bool:
    """The question asks for the largest journal entry, the ledger has figures, and no lookup returned single entries."""
    if not _LARGEST_ENTRY.search(question or ""):
        return False
    totals = [e for e in entries if e.get("tool") == "query_metrics" and _input_of(e).get("view") == "ledger" and _rows_of(e)]
    by_entry = any(any(m in _ENTRY_MEMBERS for m in _input_of(e).get("group_by") or []) for e in totals)
    listed = any(e.get("tool") == "list_documents" and _input_of(e).get("type") == "journal_lines" and _rows_of(e)
                 for e in entries)
    return bool(totals) and not by_entry and not listed


def _only_some_sources(question: str, entries: List[Dict[str, Any]]) -> bool:
    """The question is about journal entries in general, and the ledger totals cover only some sources, such as
    entries typed by hand. A question that names a kind of source is left alone."""
    if not re.search(r"\bjournal\s+(?:entry|entries)\b", question or "", re.I) or \
            re.search(r"\b(?:manual(?:ly)?|by\s+hand|sources?|adjust\w*|bank|payments?|invoices?|bills?|expenses?|income|sales)\b", question, re.I):
        return False
    totals = [_input_of(e) for e in entries if e.get("tool") == "query_metrics" and _input_of(e).get("view") == "ledger"
              and _rows_of(e)]
    whole = any(not i.get("filters") for i in totals)
    return not whole and any(one_source(i.get("filters")) for i in totals)


def lookup_problems(question: str, data: Iterable[Dict[str, Any]]) -> List[str]:
    """What the model should look up again before its answer goes out, in words for the model. Empty when nothing."""
    entries = [e for e in (data or []) if isinstance(e, dict)]
    out = [f"A lookup found nothing because its filter was wrong. {m}" for m in _filter_mistakes(entries)]
    if _entry_from_total(question, entries):
        out.append("The person asked for one journal entry, and you only have totals over many entries. Call "
                   "list_documents type journal_lines with the account filter, order by amount, limit 1; then again "
                   "filtered on that ledger.journal_id for all its lines.")
    if _only_some_sources(question, entries):
        out.append("The ledger totals cover only the source_type you filtered on, and the person asked about "
                   "journal entries of every source. Call query_metrics on the ledger again without filters.")
    return out


def _lookup_issues(question: str, entries: List[Dict[str, Any]]) -> List[str]:
    """The same problems, in words for the person, when they are still there in the final answer."""
    out = []
    if _filter_mistakes(entries):
        out.append("A lookup for this answer used a filter that does not match the books, so anything shown here as "
                   "missing or not found may be wrong. Ask again to check it.")
    if _entry_from_total(question, entries):
        out.append("No single journal entry was looked up for this answer. An amount shown as the largest entry may be "
                   "a total over many entries.")
    if _only_some_sources(question, entries):
        out.append("The journal figures here cover only entries from one source, such as those typed by hand, not every "
                   "journal entry.")
    return out


def claim_issues(question: str, data: Iterable[Dict[str, Any]], answer: str = "",
                 today: Optional[dt.date] = None) -> List[str]:
    """Plain-words problems with the answer's claim, empty when none is found.

    `data` is the turn's tool entries ({"tool", "input", "result"}). A party ranking is fine when at least one call
    grouped by the supplier or customer; it is flagged when the figures came only from individual documents."""
    entries = [e for e in (data or []) if isinstance(e, dict)]
    issues: List[str] = []
    if is_position_now(question) and not entries:
        return ["This answer was not looked up again: it repeats figures from earlier in the chat, which may be out of "
                "date. Ask again, or say \"check again\", to get the figure as of now."]
    window = _rolling_window_issue(question, entries, today or periods.today_in(settings.report_timezone))
    if window:
        issues.append(window)
    issues += _lookup_issues(question, entries)
    capped = _capped_total_issue(entries, answer)
    if capped:
        issues.append(capped)
    wrong = _wrong_name_issue(question, entries)
    if wrong:
        issues.append(wrong)
    flipped = _sign_flip_issue(entries, answer)
    if flipped:
        issues.append(flipped)
    reason = _unsupported_reason_issue(entries, answer)
    if reason:
        issues.append(reason)
    if not is_party_ranking(question):
        return issues
    if any(e.get("tool") == "query_metrics" and _groups_by_party(e) for e in entries):
        return issues
    if any(e.get("tool") == "list_documents" for e in entries):
        issues.append("This ranking was built from individual bills or invoices, not from each supplier's or "
                      "customer's total, so the order and the amounts shown may not be the real top.")
    return issues
