"""figure_formulas.py — find the working behind a figure the books do not state.

An answer often says "a net rise of AED 38,268" or "closing cash would be 5,675,002.11 if overdue items were
settled". Those numbers are not in the data; the model worked them out. This module searches the figures the tools
returned for a simple calculation that gives the same number, to the precision the answer shows:

  a column total      the sum of one field over all rows        "total outstanding"
  a share             a row over its column total (only when chance is rare)  "56% of the balance"
  a difference or sum a - b, a + b                              "net rise", "combined"
  three terms         a + b - c, a + b + c, a - b - c           "closing cash if overdue were settled"
  a ratio or growth   a / b x 100, (a - b) / b x 100            "margin", "up 12.5%"

Only a calculation found in the data counts. When none is found the figure stays plain: the page never shows a
formula it did not verify. Deterministic: no model is asked anything.
"""
from __future__ import annotations

import bisect
import re
from typing import Any, Dict, List, Optional, Tuple

#: The values searched: the largest first, so a long result cannot make the search slow.
MAX_VALUES = 90
MAX_TRIPLE_VALUES = 45


def decimals_of(text: str) -> int:
    """Digits after the decimal point in a figure as written ("1,204.50" -> 2, "45%" -> 0)."""
    m = re.search(r"\.(\d+)", text or "")
    return len(m.group(1)) if m else 0


def money(value: float) -> str:
    return f"{value:,.2f}"


def _label(item: Dict[str, Any]) -> str:
    field, row = item.get("field") or "Figure", item.get("row") or ""
    return f"{field} · {row}" if row else field


def _part(item: Dict[str, Any], sign: str = "+") -> Dict[str, Any]:
    return {"label": _label(item), "value": item["value"], "sign": sign, "report": item.get("report", ""),
            **({"earlier": True} if item.get("earlier") else {})}


def _distinct(index: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """One entry per distinct non-zero value (the first source wins), largest first."""
    seen: Dict[float, Dict[str, Any]] = {}
    for item in index:
        v = round(item["value"], 2)
        if v and v not in seen:
            seen[v] = item
    return sorted(seen.values(), key=lambda i: abs(i["value"]), reverse=True)[:MAX_VALUES]


def _within(a: float, b: float, tolerance: float) -> bool:
    return abs(a - b) <= tolerance + 1e-9


def _columns(index: List[Dict[str, Any]]) -> Dict[Tuple[str, str, str], List[Dict[str, Any]]]:
    """The rows of one field in one report and period: where a total or a share can be worked out."""
    columns: Dict[Tuple[str, str, str], List[Dict[str, Any]]] = {}
    for item in index:
        if item.get("row"):  # only a value that sits on a named row is part of a column
            columns.setdefault((item.get("report", ""), item.get("field", ""), item.get("period", "")), []).append(item)
    return {k: v for k, v in columns.items() if len(v) >= 2}


def _result(formula: str, parts: List[Dict[str, Any]], value: float, more: int = 0) -> Dict[str, Any]:
    return {"formula": formula, "parts": parts, "result": value, **({"more": more} if more else {})}


MAX_COLUMN_PARTS = 6
MAX_CANDIDATES = 40


def _score(found: Dict[str, Any], shown: set) -> int:
    """How many of a formula's parts the answer itself states: its own working beats an equal one it never shows."""
    return sum(1 for p in found["parts"] if round(abs(p["value"]), 2) in shown)


def _best(candidates: List[Dict[str, Any]], shown: set) -> Optional[Dict[str, Any]]:
    if not candidates:
        return None
    return max(candidates, key=lambda f: (_score(f, shown), -len(f["parts"])))


def _complete(found: Optional[Dict[str, Any]], shown: set) -> bool:
    """True when every part of the formula is stated in the answer, so nothing better can be found."""
    return found is not None and _score(found, shown) == len(found["parts"])


def find_formula(text: str, value: float, index: List[Dict[str, Any]],
                 shown: Optional[set] = None) -> Optional[Dict[str, Any]]:
    """The calculation behind a figure, or None: {"formula", "parts": [{label, value, sign, report}], "result"}.

    `shown` holds the figures the answer itself states (rounded to cents, unsigned). Of several calculations that
    give the same number, the one whose parts the answer states is returned, since that is the working it shows."""
    shown = shown or set()
    if not index:
        return None
    suffix = re.search(r"(%|[a-z]+)$", text.strip(), re.IGNORECASE)
    is_pct = bool(suffix and suffix.group(1) == "%")
    if suffix and not is_pct:  # "1.2M": too coarse to prove a formula
        return None
    d = decimals_of(text)
    tolerance = 0.5 * 10 ** -d
    target = abs(value)
    # A plain whole number can be a coincidence of two big numbers; only a large one is searched.
    if not is_pct and d == 0 and target < 1000:
        return None

    candidates: List[Dict[str, Any]] = []
    # Column totals and shares first: the most common calculations in an answer.
    for rows in _columns(index).values():
        total = sum(r["value"] for r in rows)
        field = (rows[0].get("field") or "the field").lower()
        if not is_pct and _within(abs(total), target, tolerance):
            candidates.append(_result(f"Total of {field} over {len(rows)} rows",
                                      [_part(r) for r in rows[:MAX_COLUMN_PARTS]], total,
                                      more=max(0, len(rows) - MAX_COLUMN_PARTS)))
        # A share is searched only where chance is rare: the row count times the rounding tolerance stays small.
        if is_pct and total and len(rows) * tolerance * 2 / 100 <= 0.05:
            for r in rows:
                if _within(abs(r["value"] / total * 100), target, tolerance):
                    candidates.append(_result(
                        f"{_label(r)} ÷ total of {field} × 100",
                        [_part(r), {"label": f"Total of {field}", "value": total, "sign": "÷",
                                    "report": r.get("report", "")}], r["value"] / total * 100))
    if is_pct:
        # A ratio of two stated figures is not searched: with a few dozen values some pair gives almost any
        # percentage by chance, so a formula found that way would prove nothing.
        return _best(candidates, shown)
    if _complete(_best(candidates, shown), shown):
        return _best(candidates, shown)

    # Two terms.
    values = _distinct(index)
    for i, a in enumerate(values):
        for b in values[i + 1:]:
            if len(candidates) >= MAX_CANDIDATES:
                break
            if _within(abs(a["value"] - b["value"]), target, tolerance):
                hi, lo = (a, b) if a["value"] >= b["value"] else (b, a)
                candidates.append(_result(f"{_label(hi)} − {_label(lo)}", [_part(hi), _part(lo, "−")],
                                          hi["value"] - lo["value"]))
            if _within(abs(a["value"] + b["value"]), target, tolerance):
                candidates.append(_result(f"{_label(a)} + {_label(b)}", [_part(a), _part(b, "+")],
                                          a["value"] + b["value"]))
    if _complete(_best(candidates, shown), shown):
        return _best(candidates, shown)

    # Three terms: for each pair, look the third one up.
    if d == 0 and target < 10_000:
        return _best(candidates, shown)
    small = values[:MAX_TRIPLE_VALUES]
    ordered = sorted(small, key=lambda i: i["value"])
    keys = [i["value"] for i in ordered]

    def lookup(wanted: float, skip: Tuple[Dict[str, Any], ...]) -> Optional[Dict[str, Any]]:
        """A value within the tolerance of `wanted`, other than those in `skip`."""
        at = bisect.bisect_left(keys, wanted - tolerance - 1e-9)
        while at < len(keys) and keys[at] <= wanted + tolerance + 1e-9:
            if all(ordered[at] is not s for s in skip):
                return ordered[at]
            at += 1
        return None

    for i, a in enumerate(small):
        for b in small[i + 1:]:
            for sign_b, bv in (("+", b["value"]), ("−", -b["value"])):
                partial = a["value"] + bv
                for sign_c, wanted in (("+", target - partial), ("−", partial - target)):
                    c = lookup(wanted, (a, b))
                    if c is None or len(candidates) >= MAX_CANDIDATES:
                        continue
                    total = partial + (c["value"] if sign_c == "+" else -c["value"])
                    if _within(abs(total), target, tolerance):
                        candidates.append(_result(f"{_label(a)} {sign_b} {_label(b)} {sign_c} {_label(c)}",
                                                  [_part(a), _part(b, sign_b), _part(c, sign_c)], total))
    return _best(candidates, shown)


# ── equations the answer writes out ──────────────────────────────────────────
# "Sum: 510,431.89 + 467,500.22 + … = 1,510,102.88" and "1,510,102.88 ÷ 4,071,317.70 = 37.1%". The answer shows its
# own working, so no search is needed: the arithmetic is checked here, and when every figure it uses traces to the
# books (or to an earlier checked equation) the result is worked out from them. A result the arithmetic does not
# give is left alone.

import ast
from typing import Callable

_NUM = r"(?:\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)"
_OPERAND = r"(?:[A-Z]{3}\s*)?" + _NUM + r"(?:\s*%)?"
_OP = r"(?:\s*[+×*÷/]\s*|\s+[−–\-x]\s+)"
_EXPR = _OPERAND + r"(?:" + _OP + _OPERAND + r")+"
_AMOUNT = r"(?:[A-Z]{3}\s*)?(" + _NUM + r")\s*(%)?"
#: "a + b = X", "X (a + b)" and "X = a + b": the result and its expression, in whichever order the answer writes them.
#: Each entry: (pattern, expression group, result group, percent group).
_EQUATIONS = (
    (re.compile(r"(?<![\w.,])(" + _EXPR + r")\s*=\s*" + _AMOUNT), 1, 2, 3),
    (re.compile(r"(?<![\w.,])" + _AMOUNT + r"\s*\(\s*(" + _EXPR + r")\s*\)"), 3, 1, 2),
    (re.compile(r"(?<![\w.,])" + _AMOUNT + r"\s*=\s*(" + _EXPR + r")(?![\d,.]\d)"), 3, 1, 2),
)
_TOKEN = re.compile(_NUM + r"%?|[+×*÷/−–\-]|\bx\b")
_PY_OP = {"+": "+", "×": "*", "*": "*", "x": "*", "÷": "/", "/": "/", "−": "-", "–": "-", "-": "-"}


def _evaluate(tokens: List[str]) -> Optional[float]:
    """The value of numbers and + − × ÷ with the usual precedence; None for anything else."""
    code = "".join(_PY_OP.get(t, f"({t[:-1].replace(',', '')}/100)" if t.endswith("%") else t.replace(",", "")) for t in tokens)
    try:
        tree = ast.parse(code, mode="eval")
    except SyntaxError:
        return None

    def walk(node: ast.AST) -> float:
        if isinstance(node, ast.Expression):
            return walk(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
            return float(node.value)
        if isinstance(node, ast.BinOp):
            a, b = walk(node.left), walk(node.right)
            if isinstance(node.op, ast.Add):
                return a + b
            if isinstance(node.op, ast.Sub):
                return a - b
            if isinstance(node.op, ast.Mult):
                return a * b
            if isinstance(node.op, ast.Div):
                return a / b
        raise ValueError("unsupported")

    try:
        return walk(tree)
    except (ValueError, ZeroDivisionError):
        return None


def verify_equations(answer: str, resolve: Callable[[str, float], Optional[Dict[str, Any]]]) -> Dict[str, Dict[str, Any]]:
    """{result text: calculated source} for each equation in `answer` that adds up and whose figures all trace.

    `resolve(text, value)` gives the part for a figure that traces to the books ({label, value, report, ...}) or
    None. A result that was verified here also counts as traced in the equations after it."""
    # Bold and underline marks around a figure must not hide it from the patterns.
    text = (answer or "").replace("**", "").replace("__", "")
    found = []
    for pattern, expr_group, result_group, pct_group in _EQUATIONS:
        for m in pattern.finditer(text):
            found.append((m.start(), m.group(expr_group), m.group(result_group), bool(m.group(pct_group))))
    derived: Dict[float, Dict[str, Any]] = {}
    out: Dict[str, Dict[str, Any]] = {}
    shown_sign = {"+": "+", "-": "−", "*": "×", "/": "÷"}
    for _, expr, result_text, is_pct in sorted(found):
        tokens = _TOKEN.findall(re.sub(r"\s+%", "%", re.sub(r"[A-Z]{3}\s*(?=\d)", "", expr)))
        numbers = [t for t in tokens if t[0].isdigit()]
        ops = [t for t in tokens if not t[0].isdigit()]
        if len(numbers) < 2 or len(ops) != len(numbers) - 1:
            continue
        result = float(result_text.replace(",", ""))
        value = _evaluate(tokens)
        if value is None:
            continue
        tolerance = 0.5 * 10 ** -decimals_of(result_text) + 1e-9
        if not (abs(value - result) <= tolerance or (is_pct and abs(value * 100 - result) <= tolerance)):
            continue
        parts: List[Dict[str, Any]] = []
        for i, number in enumerate(numbers):
            bare = number.rstrip("%")
            v = float(bare.replace(",", ""))
            part = resolve(bare, v) or derived.get(round(v, 2))
            if part is None:
                parts = []
                break
            sign = "+" if i == 0 else shown_sign[_PY_OP[ops[i - 1]]]
            parts.append({**part, "value": v, "sign": sign})
        if not parts:
            continue
        signs = [p["sign"] for p in parts[1:]]
        if all(s == "+" for s in signs) and len(parts) >= 3:
            formula = f"Sum of {len(parts)} figures"
        else:
            formula = parts[0]["label"] + "".join(f" {p['sign']} {p['label']}" for p in parts[1:])
            if is_pct and "÷" in signs:
                formula += " × 100"
        key = result_text + ("%" if is_pct else "")
        source = {"kind": "calculated", "formula": formula, "parts": parts[:MAX_COLUMN_PARTS],
                  "result": round(result, 2), "report": parts[0].get("report", ""),
                  **({"more": len(parts) - MAX_COLUMN_PARTS} if len(parts) > MAX_COLUMN_PARTS else {}),
                  **({"earlier": True} if any(p.get("earlier") for p in parts) else {})}
        out.setdefault(key, source)
        derived.setdefault(round(result, 2), {"label": formula, "report": parts[0].get("report", "")})
    return out
