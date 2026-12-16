import re
from contextvars import ContextVar
from typing import Any, Literal, Optional

Trend = Literal["up", "down", "flat"]


def pct_change(current: float, previous: float) -> float | None:
    if previous in (0, None):
        return None
    return round(((current - previous) / abs(previous)) * 100, 1)


def trend(current: float, previous: float, flat_epsilon: float = 0.5) -> Trend:
    change = pct_change(current, previous)
    if change is None:
        return "flat"
    if change > flat_epsilon:
        return "up"
    if change < -flat_epsilon:
        return "down"
    return "flat"


def safe_ratio(numerator: float, denominator: float) -> float | None:
    if not denominator:
        return None
    return round((numerator / denominator) * 100, 1)


#: The organization's currency code for the request being analysed ("AED"); None keeps the old "$" figures.
_currency: ContextVar[Optional[str]] = ContextVar("insight_currency", default=None)


def currency_from(data: Any) -> Optional[str]:
    """A 3 to 4 letter currency code the dashboard sent in `data.currency`, else None."""
    code = data.get("currency") if isinstance(data, dict) else None
    return code.upper() if isinstance(code, str) and re.fullmatch(r"[A-Za-z]{3,4}", code) else None


def set_currency(code: Optional[str]):
    return _currency.set(code)


def reset_currency(token) -> None:
    _currency.reset(token)


def fmt_money(value: float) -> str:
    abs_v = abs(value)
    sign = "-" if value < 0 else ""
    code = _currency.get()
    unit = f"{code} " if code else "$"
    if abs_v >= 1_000_000:
        return f"{sign}{unit}{abs_v / 1_000_000:.1f}M"
    if abs_v >= 1_000:
        return f"{sign}{unit}{abs_v / 1_000:.1f}K"
    return f"{sign}{unit}{abs_v:.0f}"


def fmt_pct(value: float | None) -> str:
    if value is None:
        return "n/a"
    sign = "+" if value > 0 else ""
    return f"{sign}{value:.1f}%"


def ensure_labels(labels: list[str] | None, length: int) -> list[str]:
    """Generic "P1", "P2", ... fallback when a caller sends time-series data
    without period labels (or fewer labels than data points) -- keeps the
    widget usable instead of rejecting an otherwise valid payload."""
    if labels and len(labels) >= length:
        return labels[:length]
    return [f"P{i + 1}" for i in range(length)]
