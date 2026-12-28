"""figure_sources.py — say where each figure in an answer came from.

The figure check (verifier.py) only answers "is this number somewhere in the data?". This module answers the
question a finance reader asks next: "where?". For every figure in the answer that is found in the data the tools
returned, it records the report, the line (the field and the row, such as the organization), the period and the
date of the data. The chat shows those figures underlined in green; a click opens the source.

Only figures found as they are in the data are traced (step 1 of number traceability). Figures worked out from the
data (sums, shares) are left plain for now. Deterministic: no model is asked anything.
"""
from __future__ import annotations

import re
from typing import Any, Dict, Iterable, List, Optional, Tuple

from gemini_brain.policy.figure_filter import is_exempt, known_numbers, mentions
from gemini_brain.policy.figure_formulas import find_formula, verify_equations


#: Plain names of the query_metrics views, as a finance reader knows them.
_VIEWS = {
    "pnl": "Profit and loss",
    "receivables": "Receivables (aged)",
    "payables": "Payables (aged)",
    "sales": "Sales",
    "purchases": "Purchases",
    "balance_sheet": "Balance sheet",
    "vat": "VAT",
    "bank_accounts": "Bank accounts",
    "bank_transactions": "Bank transactions",
    "inventory": "Inventory",
    "ledger": "General ledger",
    "payments": "Payments",
    "payment_settlements": "Payment settlements",
}

#: Plain names of the other data tools.
_TOOLS = {
    "list_documents": "Document list",
    "cash_forecast": "Cash forecast",
    "review_vat": "VAT review",
    "vat_return": "VAT return",
    "vat_201_draft": "VAT 201 draft",
    "app_guide": "Accutax guide",
}

#: Fields that name the row a figure sits on.
#: Fields that name the row a figure sits on, best first. The organization comes last: it is the same on every
#: row of a one-company answer, so it says nothing about which row this is.
_ROW_NAMES = ("customer_name", "supplier_name", "contact_name", "account_name", "name", "document_number", "number",
              "reference", "description", "category", "bucket", "week_ending", "week_start", "week", "month", "date",
              "period", "organization_name")

#: Fields whose numbers are not figures a reader would trace (ids, counts of pages, codes).
_SKIP_FIELD = re.compile(r"(?:^|_)(?:id|ids|code|trn|phone|page|pages|limit|offset|weeks|horizon|horizon_weeks|horizon_days)$", re.IGNORECASE)

MAX_FIGURES = 60
#: Figures that get a formula search per answer (the search is the costly part).
MAX_FORMULA_SEARCHES = 24
_MAX_DEPTH = 8


def _humanize(key: str) -> str:
    """'pnl.net_profit' -> 'Net profit'; 'totals' -> 'Totals'."""
    tail = str(key).rsplit(".", 1)[-1]
    tail = re.sub(r"_pct$", " %", tail)
    words = tail.replace("_", " ").strip()
    return (words[:1].upper() + words[1:]) if words else ""


def _as_number(value: Any) -> Optional[float]:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str) and len(value) <= 40:
        try:
            return float(value.replace(",", ""))
        except ValueError:
            return None
    return None


def _row_label(row: Dict[str, Any]) -> str:
    by_name = {key.rsplit(".", 1)[-1]: value for key, value in row.items()}
    for name in _ROW_NAMES:
        value = by_name.get(name)
        if isinstance(value, str) and value.strip():
            return value.strip()[:80]
    return ""


def _report(entry: Dict[str, Any]) -> str:
    tool = str(entry.get("tool") or "")
    result = entry.get("result") if isinstance(entry.get("result"), dict) else {}
    tool_input = entry.get("input") if isinstance(entry.get("input"), dict) else {}
    if tool == "query_metrics":
        view = str(result.get("view") or tool_input.get("view") or "")
        return _VIEWS.get(view, _humanize(view) or "Report")
    return _TOOLS.get(tool, _humanize(tool) or "Report")


def _period(entry: Dict[str, Any]) -> str:
    result = entry.get("result") if isinstance(entry.get("result"), dict) else {}
    tool_input = entry.get("input") if isinstance(entry.get("input"), dict) else {}
    notes = result.get("notes")
    if isinstance(notes, list):
        # The period note names a year; other notes (currency, row limit) do not.
        for note in notes:
            if isinstance(note, str) and re.search(r"\b20\d\d\b", note) and "currenc" not in note.lower():
                return note[:160]
    for source in (result, tool_input):
        for key in ("period", "period_label", "as_of", "date_range"):
            value = source.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()[:160]
            if isinstance(value, dict):
                start, end = value.get("start") or value.get("from"), value.get("end") or value.get("to")
                if start or end:
                    return f"{start or '…'} to {end or '…'}"
    return ""


def _walk(payload: Any, path: Tuple[str, ...], row: str, out: List[Dict[str, Any]], depth: int = 0) -> None:
    """Every number in `payload`, with the field it sits under and the row it belongs to."""
    if depth > _MAX_DEPTH:
        return
    if isinstance(payload, dict):
        row = _row_label(payload) or row
        for key, value in payload.items():
            if key in ("notes", "data_as_of", "view"):
                continue
            _walk(value, path + (str(key),), row, out, depth + 1)
        return
    if isinstance(payload, (list, tuple)):
        # How many rows a list holds is a figure too: "13 open invoices".
        if len(payload) >= 2 and all(isinstance(x, dict) for x in payload):
            out.append({"value": float(len(payload)), "field": "Rows returned", "row": ""})
        for item in payload:
            _walk(item, path, row, out, depth + 1)
        return
    field = path[-1] if path else ""
    if _SKIP_FIELD.search(field.rsplit(".", 1)[-1]):
        return
    number = _as_number(payload)
    if number is None:
        return
    # A total sits under "totals"; name it as the total of its field.
    label = _humanize(field)
    if "totals" in path[:-1]:
        label = f"Total {label[:1].lower() + label[1:]}" if label else "Total"
        row = ""
    if "rows_not_zero" in path[:-1]:
        label = f"Rows with {label[:1].lower() + label[1:]} above zero" if label else "Rows above zero"
        row = ""
    out.append({"value": number, "field": label, "row": row})


def build_index(data: Iterable[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Every number the tools returned in this turn, with its source."""
    index: List[Dict[str, Any]] = []
    for entry in data or []:
        if not isinstance(entry, dict) or not isinstance(entry.get("result"), (dict, list)):
            continue
        report = _report(entry)
        period = _period(entry)
        result = entry["result"]
        as_of = result.get("data_as_of") if isinstance(result, dict) else None
        found: List[Dict[str, Any]] = []
        _walk(result, (), "", found)
        for item in found:
            item.update(report=report, period=period, data_as_of=str(as_of)[:19] if as_of else "")
            index.append(item)
    return index


def _codes(payload: Any, out: set, depth: int = 0) -> set:
    """The account codes in `payload`, as written ("1100"): an answer may print one beside its account name."""
    if depth <= _MAX_DEPTH:
        if isinstance(payload, dict):
            for key, value in payload.items():
                if str(key).rsplit(".", 1)[-1] == "account_code" and isinstance(value, (str, int)):
                    out.add(str(value).strip())
                else:
                    _codes(value, out, depth + 1)
        elif isinstance(payload, (list, tuple)):
            for item in payload:
                _codes(item, out, depth + 1)
    return out


def _match(text: str, value: float, index: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """The source of a figure: an exact match first (to the cent), then a rounded one.

    A plain figure ("1,204") may only be the whole-number rounding of a known value. A figure written with a
    unit ("45%", "1.2M") may also be within 1% of one, and a percentage may be a fraction in the data (0.45).
    """
    exact = [i for i in index if round(abs(i["value"]), 2) == round(abs(value), 2)]
    if exact:
        return exact[0]
    unit = bool(re.search(r"(?:%|[a-z]+)$", text, re.IGNORECASE))
    candidates = (value, value / 100) if text.rstrip().endswith("%") else (value,)
    for item in index:
        known = item["value"]
        if known == 0:
            continue
        for candidate in candidates:
            if round(known) == round(candidate) and known != int(known):
                return item
            if unit and abs(known - candidate) / abs(known) <= 0.01:
                return item
    return None


def figure_sources(answer: str, data: Iterable[Dict[str, Any]],
                   earlier: Optional[List[Dict[str, Any]]] = None, *, question: str = "",
                   known: Optional[List[float]] = None, flag_unchecked: bool = True) -> Optional[Dict[str, Any]]:
    """The figure_sources block for `answer`, or None when it has no figures or the turn read no data.

    Each figure is linked to the books (green), worked out from them (blue), or, when neither works and it is a
    number that should have come from the books, marked "not checked" (amber). `question` and `known` hold numbers
    the reader typed or earlier turns fetched: those are not marked. `flag_unchecked=False` turns the amber marks
    off (an answer from the VAT law or from an uploaded file has figures the books do not hold)."""
    figures = mentions(answer or "")
    if not figures:
        return None
    # This turn's data first: a figure fetched now is cited from now, not from an older turn.
    data = list(data or [])
    codes = _codes([e.get("result") for e in data if isinstance(e, dict)], set())
    index = build_index(data) + [{**e, "earlier": True} for e in (earlier or [])]
    if not index:
        return None
    shown = {round(abs(f["value"]), 2) for f in figures}  # what the answer itself states, to prefer its own working
    reader_knows = known_numbers(question, known)
    typed = known_numbers(question)  # the reader's own assumptions: "if I cut expenses by 15%"

    def resolve(text: str, value: float) -> Optional[Dict[str, Any]]:
        hit = _match(text, value, index)
        if hit is None:
            if round(abs(value), 2) in typed:
                return {"label": "Your figure", "report": ""}
            return None
        return {"label": (hit.get("field") or "Figure") + (f" · {hit['row']}" if hit.get("row") else ""), "report": hit.get("report", ""),
                **({"earlier": True} if hit.get("earlier") else {})}

    equations = verify_equations(answer or "", resolve)
    traced: List[Dict[str, Any]] = []
    seen = set()
    checked = linked = calculated = unchecked = 0
    searched = 0
    for f in figures:
        text, value = f["text"], f["value"]
        source = _match(text, value, index)
        entry: Optional[Dict[str, Any]] = None
        if source is not None and source.get("field") == "Rows returned" and is_exempt(f, reader_knows):
            continue  # "30 days" must not be linked to a list that happens to hold 30 rows
        if source is not None:
            entry = {"text": text, "value": value, "source": {
                k: source[k] for k in ("report", "field", "row", "period", "data_as_of", "earlier") if source.get(k)}}
        elif text in equations:
            entry = {"text": text, "value": value, "source": equations[text]}
        elif searched < MAX_FORMULA_SEARCHES:
            searched += 1
            found = find_formula(text, value, index, shown)
            if found:
                parts = found["parts"]
                entry = {"text": text, "value": value, "source": {
                    "kind": "calculated", "formula": found["formula"],
                    "parts": [{**p, "value": round(p["value"], 2)} for p in parts],
                    **({"more": found["more"]} if found.get("more") else {}),
                    "result": round(found["result"], 2),
                    "report": parts[0].get("report", ""),
                    **({"earlier": True} if any(p.get("earlier") for p in parts) else {}),
                }}
        if entry is None:
            if not flag_unchecked or text in codes or is_exempt(f, reader_knows):
                continue
            entry = {"text": text, "value": value, "source": {"kind": "unchecked"}}
        checked += 1
        kind = entry["source"].get("kind")
        if kind == "unchecked":
            unchecked += 1
        else:
            linked += 1
            calculated += kind == "calculated"
        if text in seen or len(traced) >= MAX_FIGURES:
            continue
        seen.add(text)
        traced.append(entry)
    if not traced:
        return None
    return {"type": "figure_sources", "figures": traced, "checked": checked, "traced": linked,
            "calculated": calculated, "unchecked": unchecked}


def badge_agrees(verification: Optional[Dict[str, Any]], traced: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """The badge and the footer under an answer must agree. A figure the footer marks "not checked" is not counted
    as verified by the badge: it joins the unmatched figures, so the badge reads "1 unverified" and names it."""
    if not verification or not traced or not traced.get("unchecked"):
        return verification
    unchecked = [f["text"] for f in traced.get("figures") or []
                 if isinstance(f, dict) and (f.get("source") or {}).get("kind") == "unchecked"]
    unmatched = list(verification.get("unmatched") or [])
    extra = [t for t in dict.fromkeys(unchecked) if t not in unmatched]
    if not extra:
        return verification
    out = dict(verification)
    out["unmatched"] = unmatched + extra
    out["matched"] = max(0, int(out.get("matched") or 0) - len(extra))
    out["grounded"] = False
    checked = int(out.get("checked") or 0)
    if checked:
        out["grounding_rate"] = round(out["matched"] / checked, 3)
    return out
