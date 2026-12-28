"""KAN-39 (COGS called unusual), KAN-40 (non-operating expense netted into operating), KAN-42 (polish)."""
from pathlib import Path

import yaml

from gemini_brain.agent import prompt

MODEL = Path(__file__).resolve().parents[3] / "semantic" / "model"
FRONTEND = Path(__file__).resolve().parents[3] / "frontend" / "src" / "components" / "IntroSuggestions.jsx"


def _measures():
    cube = yaml.safe_load((MODEL / "cubes" / "gl_lines.yml").read_text(encoding="utf-8"))
    return {m["name"]: m for c in cube["cubes"] for m in c.get("measures", [])}


def test_non_operating_expense_is_its_own_measure():
    measures = _measures()
    assert "non_operating_expenses" in measures
    operating = measures["operating_expenses"]["filters"][0]["sql"]
    non_operating = measures["non_operating_expenses"]["filters"][0]["sql"]
    assert "NOT LIKE '%non-operating%'" in operating and "NOT LIKE '%other expense%'" in operating
    assert "LIKE '%non-operating%'" in non_operating and "LIKE '%other expense%'" in non_operating


def test_totals_and_net_profit_still_count_every_expense():
    measures = _measures()
    assert "{non_operating_expenses}" in measures["total_expenses"]["sql"]
    assert "{non_operating_expenses}" in measures["net_profit"]["sql"]
    assert "{operating_expenses}" in measures["net_profit"]["sql"]


def test_pnl_view_exposes_the_new_measure():
    view = yaml.safe_load((MODEL / "views" / "pnl.yml").read_text(encoding="utf-8"))
    includes = view["views"][0]["cubes"][0]["includes"]
    assert "non_operating_expenses" in includes and "operating_expenses" in includes


def test_prompt_keeps_operating_and_non_operating_apart():
    assert "non_operating_expenses" in prompt.RULES
    assert "never\n  add one into the other" in prompt.RULES or "never add one into the other" in " ".join(prompt.RULES.split())


def test_prompt_does_not_call_cogs_on_sales_invoices_unusual():
    flat = " ".join(prompt.RULES.split())
    assert "sales invoice posting to a Cost of Sales account" in flat
    assert "Never call it unusual" in flat


def test_prompt_asks_for_future_period_warning_and_plain_statuses():
    flat = " ".join(prompt.RULES.split())
    assert "A period that ends after today" in flat and "in every mode" in flat
    assert '"Partially paid", not PARTIALLY_PAID' in flat


def test_every_starter_button_has_an_accessible_name():
    source = FRONTEND.read_text(encoding="utf-8")
    # Every button shows its name as text; the icon beside it is hidden from screen readers.
    assert source.count("<button") == 2
    assert '<span className="need-title">{n.label}: {n.value}</span>' in source and "<span>{label}</span>" in source
