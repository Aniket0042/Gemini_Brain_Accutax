"""verifier.py — check that every figure in the prose came from the data.

This is the accuracy control that turns "the model said AED 1.2M" into "AED 1.2M
appears in row 3 of the payload". It runs after narration and before the answer
reaches the user.

It is deliberately deterministic: no model is asked to grade another model.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Set

# Numbers as they appear in narration: 1,234.56 · 1.2M · 45% · AED 94,000
# The trailing guard rejects a digit continuing the number but must allow a
# sentence-ending period, so it checks for "." only when a digit follows it.
_NUMBER = re.compile(
    # Letter suffixes need a word boundary: "13 bills" is 13, not 13 billion.
    r"(?<![\w.,])(\d[\d,]*(?:\.\d+)?)\s*(%|(?:k|m|bn|b)\b)?(?![\d,]|\.\d)",
    re.IGNORECASE,
)

_SCALE = {"k": 1_000, "m": 1_000_000, "b": 1_000_000_000, "bn": 1_000_000_000}

#: Text that holds digits but no figure: dates ("30 Sep 2026", "Dec 31", "13–16 Jul", "2026-10-28", "28/07/2026",
#: "the 28th day") and the length of a number ("a 15-digit TRN"). Blanked out before the figures are read, so a day of
#: the month is never checked as an amount.
_MONTH = (r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sep(?:t(?:ember)?)?|"
          r"oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)")
_NOT_FIGURES = re.compile(
    r"\b\d{4}-\d{2}-\d{2}\b"
    r"|\b\d{1,2}[/.]\d{1,2}[/.]\d{2,4}\b"
    rf"|\b\d{{1,2}}(?:st|nd|rd|th)?(?:\s*[–-]\s*\d{{1,2}}(?:st|nd|rd|th)?)?\s+{_MONTH}\b\.?(?:,?\s+\d{{4}})?"
    rf"|\b{_MONTH}\.?\s+\d{{1,2}}(?:st|nd|rd|th)?\b(?:\s*[–-]\s*\d{{1,2}}\b)?(?:,?\s+\d{{4}})?"
    r"|\b\d{1,2}(?:st|nd|rd|th)\s+(?:calendar\s+)?day\b"
    r"|\b\d+[- ]digits?\b"
    # References, not amounts: VAT return boxes ("Box 1b", "Boxes 3 and 10", a bare "1b" in a box table), articles,
    # clauses and numbered laws ("Article 53", "Article 59(5)", "Decree-Law No. 8", "Cabinet Decision No. 129").
    r"|\b(?:box(?:es)?|article|art\.|clause|section|no\.)\s*\d+[a-g]?(?:\(\d+\))?"
    r"(?:\s*(?:and|or|to|&|,|–|-)\s*(?:box\s*)?\d+[a-g]?(?:\(\d+\))?)*"
    r"|\b1[a-g]\b"
    # The form's name: "VAT 201", "Form 201", "201 return".
    r"|\b(?:vat|form)\s*201\b|\b201\s+(?:return|draft|form)\b",
    re.IGNORECASE,
)


def _figure_text(text: str) -> str:
    """`text` with dates and number lengths blanked out: what is left holds only figures."""
    return _NOT_FIGURES.sub(" ", text or "")


#: Figures that are almost never data claims — years, small ordinals, list counts.
_IGNORED = {0.0, 1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0, 9.0, 10.0, 11.0, 12.0}


@dataclass
class VerificationReport:
    checked: int = 0
    matched: int = 0
    unmatched: List[str] = field(default_factory=list)
    skipped: int = 0
    enforced: bool = False
    #: "payload" (any number in the data), "attributed" (each org's own data)
    #: or "computed" (the answer was written in code from the data).
    method: str = "payload"
    #: Figures stated for one organization that belong to another.
    misattributed: List[str] = field(default_factory=list)

    @property
    def grounded(self) -> bool:
        return not self.unmatched

    @property
    def grounding_rate(self) -> float:
        return 1.0 if self.checked == 0 else self.matched / self.checked

    def to_public(self) -> Dict[str, Any]:
        return {
            "checked": self.checked,
            "matched": self.matched,
            "unmatched": self.unmatched[:10],
            "grounding_rate": round(self.grounding_rate, 4),
            "grounded": self.grounded,
            "enforced": self.enforced,
            "method": self.method,
            "misattributed": self.misattributed[:10],
        }


def _collect_numbers(payload: Any, out: Set[float], depth: int = 0) -> None:
    """Walk a payload collecting every numeric value it contains."""
    if depth > 8:
        return
    if isinstance(payload, bool):
        return
    if isinstance(payload, (int, float)):
        out.add(float(payload))
        return
    if isinstance(payload, str):
        # Numeric strings are common in these payloads ("1234.50").
        try:
            out.add(float(payload.replace(",", "")))
        except ValueError:
            # A short reference with letters and digits ("CS 67832", "INV-2026-0451"): its number may be quoted alone.
            if len(payload) <= 40 and re.search(r"[A-Za-z]", payload):
                out.update(float(d) for d in re.findall(r"\d{3,}", payload))
        return
    if isinstance(payload, dict):
        for v in payload.values():
            _collect_numbers(v, out, depth + 1)
        return
    if isinstance(payload, (list, tuple)):
        for v in payload:
            _collect_numbers(v, out, depth + 1)


def _derived(values: Set[float]) -> Set[float]:
    """Figures a reader would reasonably expect to be derivable from the data.

    Sums and simple ratios of retrieved values are legitimate even though they
    do not appear verbatim — but only when the metric layer computed them, so
    this stays deliberately narrow: totals and pairwise percentages.
    """
    extra: Set[float] = set()
    vals = [v for v in values if v not in _IGNORED][:60]
    total = sum(vals)
    if total:
        extra.add(total)
    # Share-of-total is the most common derived figure in these answers, so the
    # total is a denominator candidate alongside the individual values.
    denominators = vals[:25] + ([total] if total else [])
    for a in vals[:25]:
        for b in denominators:
            if b:
                pct = a / b * 100
                if 0 < pct < 1000:
                    extra.add(round(pct, 1))
    return extra


#: How list_documents says that its result stopped at the row limit.
CUT_SHORT = "there may be more"


def _entry_totals(payload: Any) -> Set[float]:
    """The debit total of each journal entry whose lines were read: an answer that shows the lines often adds them up.
    Only entries whose debits equal their credits count, and a result that hit its row limit (it may miss lines) is
    left out, so a partial entry never vouches for a total."""
    out: Set[float] = set()
    for result in payload if isinstance(payload, (list, tuple)) else [payload]:
        rows = result.get("rows") if isinstance(result, dict) else None
        if not isinstance(rows, list) or any(CUT_SHORT in str(n) for n in result.get("notes") or []):
            continue
        entries: Dict[str, List[float]] = {}
        for row in rows:
            if not isinstance(row, dict) or not row.get("journal_id") or "debit" not in row or "credit" not in row:
                continue
            try:
                debit, credit = float(row["debit"] or 0), float(row["credit"] or 0)
            except (TypeError, ValueError):
                continue
            total = entries.setdefault(str(row["journal_id"]), [0.0, 0.0])
            total[0] += debit
            total[1] += credit
        out.update(round(d, 2) for d, c in entries.values() if d and abs(d - c) < 0.005)
    return out


def _tolerant_match(value: float, known: Set[float]) -> bool:
    """Match with tolerance for rounding and unit scaling in prose."""
    for candidate in (value, value / 100):
        for k in known:
            if k == 0:
                if abs(candidate) < 1e-9:
                    return True
                continue
            # Within 1% covers "AED 1.2M" written for 1,203,455.
            if abs(k - candidate) / abs(k) <= 0.01:
                return True
            if round(k) == round(candidate):
                return True
    return False


def verify_answer(
    answer: str,
    payload: Any,
    *,
    enforce: bool = False,
    allow_derived: bool = True,
) -> VerificationReport:
    """Check every number in ``answer`` against ``payload``.

    ``enforce=False`` runs the check in shadow mode: the report is produced and
    logged but the answer is untouched. Ship that way first, tune tolerance on
    real traffic, then turn enforcement on.
    """
    report = VerificationReport(enforced=enforce)
    if not answer:
        return report

    known: Set[float] = set()
    _collect_numbers(payload, known)
    if allow_derived and known:
        known |= _derived(known) | _entry_totals(payload)
    if allow_derived and known:
        # The result of arithmetic the answer writes out ("a + b + c = X", "X (a ÷ b)") is checked too: when the sum
        # adds up and every figure in it is known, X is not an unsupported figure.
        from gemini_brain.policy.figure_formulas import verify_equations
        cents = {round(abs(k), 2) for k in known}
        for key in verify_equations(answer, lambda t, v: {"label": "", "report": ""} if round(abs(v), 2) in cents else None):
            known.add(float(key.rstrip("%").replace(",", "")))

    for raw, suffix in _NUMBER.findall(_figure_text(answer)):
        try:
            value = float(raw.replace(",", ""))
        except ValueError:
            continue

        suffix = (suffix or "").lower()
        if suffix and suffix != "%":
            value *= _SCALE.get(suffix, 1)

        # Years and tiny ordinals carry no financial claim.
        if value in _IGNORED or (1900 <= value <= 2100 and value == int(value) and not suffix):
            report.skipped += 1
            continue

        report.checked += 1
        if _tolerant_match(value, known):
            report.matched += 1
        else:
            label = f"{raw}{suffix}" if suffix else raw
            report.unmatched.append(label)

    return report


# ── sums the answer writes out ───────────────────────────────────────────────
# The model adds figures in its head and gets it wrong ("AED 7,059.00 (3,549.00 + 1,953.00 + 1,921.50)": the sum is
# 7,423.50), and the figure check above can still match a wrong total against some other number in the data. When
# the answer shows the arithmetic, the result is checked here and put right.

_AMT = r"(?:[A-Z]{3}\s*)?(-?\d{1,3}(?:,\d{3})+(?:\.\d+)?|-?\d+(?:\.\d+)?)(?![\d%])"
_OP = r"\s+([+\-−–])\s+"
_EXPR = _AMT + r"(?:" + _OP + _AMT + r")+"
#: "7,059.00 (3,549.00 + 1,953.00 + 1,921.50" and "3,549.00 + 1,953.00 = 5,502.00".
# A parenthesis that goes on to say "= result" is a complete equation of its own ("plus overdue receivables of
# 3,344,208.47 (3,447,097.67 + 3,344,208.47 = 6,791,306.14)"): the figure before it is not its result. The lookahead
# also stops the expression from being cut short, before a further "+ term" or inside a number.
_RESULT_FIRST = re.compile(r"(?<![\w.,\-])" + _AMT + r"\s*\(\s*(" + _EXPR + r")(?!\d|[.,]\d|\s*[=+\-−–])")
_RESULT_LAST = re.compile(r"(?<![\w.,\-])(" + _EXPR + r")\s*=\s*" + _AMT)
_TERM = re.compile(r"(^|" + _OP + r")" + _AMT)


def _value(text: str) -> float:
    return float(text.replace(",", ""))


def _evaluate(expr: str) -> float:
    total = 0.0
    for m in _TERM.finditer(expr):
        sign = -1.0 if (m.group(2) or "+") in "-−–" else 1.0
        total += sign * _value(m.group(3))
    return round(total, 2)


def _formatted(value: float, like: str) -> str:
    """`value` written the way `like` is: thousands separators and decimals as there."""
    decimals = len(like.split(".", 1)[1]) if "." in like else 0
    text = f"{value:,.{decimals}f}" if "," in like or abs(value) < 1000 else f"{value:.{decimals}f}"
    return text


def fix_sums(answer: str) -> tuple:
    """(answer, fixes): every written-out sum whose result is wrong gets the right result. `fixes` lists
    "wrong -> right (expression)" for the note under the answer and the log."""
    if not answer:
        return answer, []
    fixes: List[str] = []
    spans: List[tuple] = []  # (start, end, replacement)
    # Dates and references ("Box 1", "Article 59") blanked to spaces of the same length, so positions still match.
    figures_only = _NOT_FIGURES.sub(lambda m: " " * len(m.group(0)), answer)
    for pattern, result_first in ((_RESULT_FIRST, True), (_RESULT_LAST, False)):
        for m in pattern.finditer(figures_only):
            # The result is the first group ("X (a + b") or the last one ("a + b = X").
            expr = m.group(2 if result_first else 1)
            result_group_idx = 1 if result_first else m.lastindex
            shown = m.group(result_group_idx)
            try:
                right, said = _evaluate(expr), _value(shown)
            except ValueError:
                continue
            if abs(right - said) <= 0.01:
                continue
            start, end = m.span(result_group_idx)
            if any(s < end and start < e for s, e, _ in spans):
                continue
            new = _formatted(right, shown)
            spans.append((start, end, new))
            fixes.append(f"{shown} -> {new} ({' '.join(expr.split())})")
    for start, end, new in sorted(spans, reverse=True):
        answer = answer[:start] + new + answer[end:]
    return answer, fixes


def strictness_note(report: VerificationReport) -> str:
    """A short line to append when figures could not be verified."""
    if report.grounded or not report.unmatched:
        return ""
    figures = ", ".join(report.unmatched[:3])
    return (
        f"\n\n> **Unverified figures:** {figures} could not be traced to the retrieved "
        f"data. Treat them as indicative and re-run at a higher effort level to confirm."
    )


def _numbers_in(text: str) -> List[tuple]:
    """(label, value) for every figure in `text` that carries a data claim."""
    found = []
    for raw, suffix in _NUMBER.findall(_figure_text(text)):
        try:
            value = float(raw.replace(",", ""))
        except ValueError:
            continue
        suffix = (suffix or "").lower()
        if suffix and suffix != "%":
            value *= _SCALE.get(suffix, 1)
        if value in _IGNORED or (1900 <= value <= 2100 and value == int(value) and not suffix):
            continue
        found.append((f"{raw}{suffix}" if suffix else raw, value))
    return found


def _gaps(values: Set[float]) -> Set[float]:
    """Differences between the figures of the organizations a line compares."""
    vals = [v for v in values if v not in _IGNORED][:40]
    return {round(abs(a - b), 2) for i, a in enumerate(vals) for b in vals[i + 1:]}


def verify_attributed(answer: str, org_payloads: Dict[str, Any], shared: Any = None) -> VerificationReport:
    """Check each figure against the data of the organization the sentence names.

    The plain check pooled every organization's numbers and every ratio
    between them, so with ten organizations almost any number matched: a
    wrong 41.40-point gap passed as "verified". Here a line that names
    organizations may only use their figures, their sums, shares and the gaps
    between them; a line that names none is checked against everything.
    `shared` holds figures valid for any line (totals computed in code).
    """
    report = VerificationReport(method="attributed")
    if not answer:
        return report
    names = sorted(org_payloads, key=len, reverse=True)
    patterns = {n: re.compile(r"(?<!\w)" + re.escape(n) + r"(?!\w)") for n in names if n}
    own: Dict[str, Set[float]] = {}
    for name in names:
        own[name] = set()
        _collect_numbers(org_payloads[name], own[name])
    common: Set[float] = set()
    _collect_numbers(shared, common)
    everything = set(common).union(*own.values()) if own else set(common)
    everything |= _derived(everything)

    for line in answer.splitlines():
        numbers = _numbers_in(line)
        if not numbers:
            continue
        named, rest = [], line
        for name in names:  # longest first, so "..._Org10" is taken before "..._Org1"
            if patterns[name].search(rest):
                named.append(name)
                rest = patterns[name].sub(" ", rest)
        if named:
            scope = set(common).union(*(own[n] for n in named))
            known = scope | _derived(scope) | (_gaps(scope) if len(named) > 1 else set())
        else:
            known = everything
        for label, value in numbers:
            report.checked += 1
            if _tolerant_match(value, known):
                report.matched += 1
                continue
            report.unmatched.append(label)
            other = next((n for n in names if n not in named and _tolerant_match(value, own[n])), None)
            if named and other:
                report.misattributed.append(f"{label} (belongs to {other}, not {', '.join(named)})")
    return report


def unverified_note(report: VerificationReport) -> str:
    """A visible line under an answer whose figures could not all be traced."""
    if report.grounded:
        return ""
    if report.misattributed:
        return ("\n\n> **Check these figures:** " + "; ".join(report.misattributed[:3])
                + ". The tables below show each organization's own figures.")
    return ("\n\n> **Unverified figures:** " + ", ".join(report.unmatched[:3])
            + " could not be traced to the retrieved data. Rely on the tables below.")
