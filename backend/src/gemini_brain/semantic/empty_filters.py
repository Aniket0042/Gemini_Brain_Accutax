"""
empty_filters.py — Why a lookup with a category filter found nothing.

A model that filters on a value the books do not use gets no rows, and tends to report "there are none". KAN-242:
`ledger.account_type = "Cost of Sales"` matched nothing, because that value is an account_sub_type, and the answer said
the ledger had no cost of sales accounts next to a cost of sales total that was not zero.

After an empty result this module reads which values the books do hold, and says what to use instead. A filter that
is certainly wrong (the value sits in another column, or is spelled in another case) is returned as a mistake; a value
that is simply absent is only a note, since "no void invoices" can be the true answer.
"""
from __future__ import annotations

import logging
import time
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from gemini_brain.semantic import cube_client
from gemini_brain.semantic.catalog import View

logger = logging.getLogger("gemini_brain.semantic.empty_filters")

#: Dimensions with a short, closed list of values.
CATEGORIES = ("account_type", "account_sub_type", "source_type", "status", "document_type", "direction",
              "payment_type", "aging_bucket")
#: Columns whose values models mix up. account_name is only searched, never listed: a chart of accounts is long.
ACCOUNT_COLUMNS = ("account_type", "account_sub_type", "account_name")
MAX_VALUES_SHOWN, PROBE_LIMIT, PROBE_SECONDS = 20, 500, 5.0


def explain(query: Dict[str, Any], view: View, *, organization_ids: Sequence[int], subject: str,
            deadline: float) -> Tuple[Optional[str], Optional[str]]:
    """(note, mistake) for a query that returned no rows. Both None when there is nothing to say. Never raises
    CubeError: the empty result itself is still a valid answer."""
    checked = [f for f in query.get("filters") or []
               if f.get("operator") == "equals" and _short(f["member"]) in CATEGORIES + ("account_name",)
               and f["member"] in view.dimensions]
    if not checked:
        return None, None
    try:
        held = _values_held(query, view, [f["member"] for f in checked], organization_ids, subject, deadline)
    except cube_client.CubeError as e:
        logger.info("empty_filters: values of %s not read: %s", view.name, e)
        return None, None
    if not any(held.values()):
        return None, None  # nothing at all in this period: the filter is not the reason
    notes: List[str] = []
    mistakes: List[str] = []
    for f in checked:
        member, wanted = f["member"], f.get("values") or []
        if any(v in held[member] for v in wanted):
            continue
        for value in wanted:
            better = _better_filter(member, value, held)
            if better:
                mistakes.append(better)
        if _short(member) in CATEGORIES and held[member]:
            shown = sorted(held[member])
            notes.append(f"{member} holds these values here: {', '.join(shown[:MAX_VALUES_SHOWN])}"
                         + (", and more." if len(shown) > MAX_VALUES_SHOWN else "."))
    if mistakes:
        text = " ".join(mistakes)
        return " ".join([f"WRONG FILTER: {text} Call the tool again with the right filter. Never report this empty "
                         "result as 'none' or 'not found'.", *notes]), text
    if notes:
        return "No row matched the filter. " + " ".join(notes) + " Check the value before you say there are none.", None
    return None, None


def _short(member: str) -> str:
    return member.split(".", 1)[-1]


def _values_held(query: Dict[str, Any], view: View, members: List[str], organization_ids: Sequence[int], subject: str,
                 deadline: float) -> Dict[str, Set[str]]:
    """member -> its values in the same period, without the query's filters."""
    if any(_short(m) in ACCOUNT_COLUMNS for m in members):
        members = members + [f"{view.name}.{c}" for c in ACCOUNT_COLUMNS]
    members = [m for m in dict.fromkeys(members) if m in view.dimensions]
    probe: Dict[str, Any] = {"measures": query["measures"][:1], "dimensions": members, "limit": PROBE_LIMIT}
    if query.get("timeDimensions"):
        probe["timeDimensions"] = [{k: v for k, v in t.items() if k != "granularity"} for t in query["timeDimensions"]]
    result = cube_client.load(probe, organization_ids=organization_ids, subject=subject,
                              deadline=min(deadline, time.monotonic() + PROBE_SECONDS))
    return {m: {str(r[m]) for r in result.rows if r.get(m) not in (None, "")} for m in members}


def _better_filter(member: str, value: str, held: Dict[str, Set[str]]) -> Optional[str]:
    """What to filter on instead, when the value is in the books under another spelling or column."""
    wanted = value.strip().lower()
    for other in [member, *(m for m in held if m != member)]:
        match = next((v for v in sorted(held[other]) if v.strip().lower() == wanted), None)
        if match is None:
            continue
        if other == member:
            return f"{member} is written {match!r}, not {value!r}."
        return f"{value!r} is a value of {other}, not of {member}. Filter {other} equals {match!r}."
    return None
