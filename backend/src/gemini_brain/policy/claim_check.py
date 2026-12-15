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
"""
from __future__ import annotations

import re
from typing import Any, Dict, Iterable, List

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


def claim_issues(question: str, data: Iterable[Dict[str, Any]]) -> List[str]:
    """Plain-words problems with the answer's claim, empty when none is found.

    `data` is the turn's tool entries ({"tool", "input", "result"}). A party ranking is fine when at least one call
    grouped by the supplier or customer; it is flagged when the figures came only from individual documents."""
    entries = [e for e in (data or []) if isinstance(e, dict)]
    if is_position_now(question) and not entries:
        return ["This answer was not looked up again: it repeats figures from earlier in the chat, which may be out of "
                "date. Ask again, or say \"check again\", to get the figure as of now."]
    if not is_party_ranking(question):
        return []
    if any(e.get("tool") == "query_metrics" and _groups_by_party(e) for e in entries):
        return []
    if any(e.get("tool") == "list_documents" for e in entries):
        return ["This ranking was built from individual bills or invoices, not from each supplier's or customer's "
                "total, so the order and the amounts shown may not be the real top."]
    return []
