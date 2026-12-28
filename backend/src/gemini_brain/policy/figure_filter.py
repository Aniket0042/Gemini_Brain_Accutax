"""figure_filter.py — which numbers in an answer are figures a reader would want checked.

figure_sources.py links every figure it can to the books. A figure that it cannot link is marked "not checked",
but only when it is the kind of number that should have come from the books. A reference, a time, a list number,
a rate set by law or a number the user typed in the question is not: marking those would be noise, and noise
teaches readers to ignore the mark.

Deterministic: no model is asked anything.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Set

from gemini_brain.policy.verifier import _IGNORED, _SCALE, _figure_text

# A comma ending a clause ("AED 13,359.00, giving") does not hide the figure (the verifier's pattern would).
_NUMBER = re.compile(
    r"(?<![\w.,])(\d[\d,]*(?:\.\d+)?)\s*(%|(?:k|m|bn|b)\b)?(?!\d|,\d|\.\d)",
    re.IGNORECASE,
)

# Dates written 13-Dec-26 or 07-Mar-2027 (week-ending columns): no figure in them.
_DASH_DATE = re.compile(r"\b\d{1,2}-[A-Za-z]{3}-\d{2,4}\b")
# Ranges, period lengths and period numbers: "1–30 days", "31-60", "61 to 90 days", "90-day", "week 13", "Q3".
_RANGE = re.compile(
    r"\b\d+\s?[–—-]\s?\d+\b|\b\d+\s+to\s+\d+(?=\s+days?\b)|\b\d+-(?:day|week|month|quarter|year)s?\b"
    r"|\b(?:week|day|month|quarter|q)\s*\d{1,3}\b",
    re.IGNORECASE,
)

# A document number of several parts ("JE-6-2026-00003053") and the address of a link: digits, but no figure. Taken out
# first, or the range pattern eats "6-2026" and leaves "00003053" looking like an amount. That a quoted number is
# really in the books is checked by the verifier.
_DOCUMENT_NUMBER = re.compile(r"(?<![\w-])[A-Za-z][A-Za-z0-9]*(?:-[A-Za-z0-9]+)+-\d+(?![\w-]|[.,]\d)")
_LINK_ADDRESS = re.compile(r"(?<=\])\([^)\s]+\)")

#: A length of time follows: "30 days", "6 months".
_TIME_UNIT = re.compile(
    r"^\s*(?:working\s+|business\s+|calendar\s+)?(?:day|week|month|quarter|year|hour|minute)s?\b", re.IGNORECASE)
#: A label that makes the number a position, not an amount: "step 2", "rule 3", "no. 4", "#5".
_LABEL_BEFORE = re.compile(
    r"(?:step|rule|point|option|item|no\.?|number|#|page|section|part|tier|phase|level|rank|figure|table|record|invoice|bill|receipt|document|doc|ref|reference|id|order|journal|entry|quote|quotation|voucher|payment|po)\s*$",
    re.IGNORECASE)
#: A reference or a time: "INV-0451", "CS/2026", "+971", "10:30".
_REFERENCE_BEFORE = re.compile(r"(?:[A-Za-z]{2,}[-/]\s?|[+#]|\d:|:)$")
_REFERENCE_AFTER = re.compile(r"^(?:[-/:]\d)")
#: Rates and thresholds set by UAE law, which an answer may state without any data behind them.
_LAW_PERCENT = {5.0, 9.0, 100.0}
_LAW_AMOUNTS = {375_000.0, 187_500.0}

CONTEXT = 30


def mentions(text: str) -> List[Dict[str, Any]]:
    """Every figure in `text` that carries a data claim, with the words around it:
    [{"text": as written, "value", "suffix", "before", "after", "line_before"}]."""
    text = _DOCUMENT_NUMBER.sub(" ", _LINK_ADDRESS.sub(" ", text or ""))
    cleaned = _figure_text(_RANGE.sub(" ", _DASH_DATE.sub(" ", text or "")))
    found: List[Dict[str, Any]] = []
    for m in _NUMBER.finditer(cleaned):
        raw = m.group(1).rstrip(",")
        try:
            value = float(raw.replace(",", ""))
        except ValueError:
            continue
        suffix = (m.group(2) or "").lower()
        if suffix and suffix != "%":
            value *= _SCALE.get(suffix, 1)
        # Small whole numbers are list counts and ordinals, but "8%" is a rate: a figure.
        if (value in _IGNORED and suffix != "%") or (1900 <= value <= 2100 and value == int(value) and not suffix):
            continue
        start = cleaned.rfind("\n", 0, m.start()) + 1
        found.append({
            "text": f"{raw}{suffix}" if suffix else raw,
            "value": value,
            "suffix": suffix,
            "before": cleaned[max(0, m.start() - CONTEXT):m.start()],
            "after": cleaned[m.end():m.end() + CONTEXT],
            "line_before": cleaned[start:m.start()],
        })
    return found


def is_exempt(mention: Dict[str, Any], known: Set[float]) -> bool:
    """True when this number need not come from the books: it is not marked "not checked" if nothing links it.

    `known` holds numbers the reader supplied or earlier turns fetched (unsigned, rounded to cents)."""
    value, suffix = mention["value"], mention["suffix"]
    before, after = mention["before"], mention["after"]
    if round(abs(value), 2) in known:
        return True
    if suffix == "%" and value in _LAW_PERCENT:
        return True
    if not suffix and value in _LAW_AMOUNTS:
        return True
    if not suffix and _TIME_UNIT.match(after) and value == int(value) and value <= 400:
        return True  # a payment term or a count of days
    if _LABEL_BEFORE.search(before) or _REFERENCE_BEFORE.search(before) or _REFERENCE_AFTER.match(after):
        return True
    # The number that starts a numbered list item: "3." or "3)".
    if not mention["line_before"].strip(" *_#>-|") and re.match(r"^[.)]", after):
        return True
    # A group of digits beside other groups: a phone number written "50 123 4567".
    if (not suffix and re.fullmatch(r"\d{2,4}", mention["text"])
            and (re.search(r"\d\s$", before) or re.match(r"^\s\d{3,4}\b", after))):
        return True
    # An identifier written as one long run of digits (a TRN, an account number).
    if not suffix and "," not in mention["text"] and "." not in mention["text"] and len(mention["text"]) >= 9:
        return True
    return False


def known_numbers(*sources: Any) -> Set[float]:
    """Unsigned cent-rounded values of the numbers in the given texts and number lists."""
    out: Set[float] = set()
    for source in sources:
        if isinstance(source, str):
            out.update(round(abs(m["value"]), 2) for m in mentions(source))
        elif source:
            out.update(round(abs(float(v)), 2) for v in source if isinstance(v, (int, float)) and not isinstance(v, bool))
    return out
