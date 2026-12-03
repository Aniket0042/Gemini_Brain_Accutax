"""
chart_tool.py — make_chart: the model says the person wants to see the figures as a picture.

It is a control tool: it fetches nothing and draws nothing. The agent loop records the call, and agent/preview.py
merges it into the turn's delivery, so the chart is built by the same code and from the same rows (this turn's tool
results) as a chart the wording asked for ("show a bar chart"). The keyword detector in artifacts/delivery.py stays
the fast path; this tool covers the wordings it does not know, in any language.
"""
from __future__ import annotations

from typing import Any, Dict, Optional

#: The chart kinds artifacts/delivery.py knows (Delivery.chart_hint).
CHART_TYPES = ("bar", "hbar", "stacked_bar", "line", "area", "pie", "donut", "waterfall")
NAME = "make_chart"

SPEC = {"toolSpec": {
    "name": NAME,
    "description": (
        "Call this when the person wants to see the figures as a chart, graph, picture or any other visual, in any "
        "words or language. It draws nothing itself: code attaches the chart below your answer, built from this turn's "
        "figure tools. Fetch the figures in the same turn. Do not call it for the chart of accounts, an invoice layout, "
        "or a question that does not ask for a visual."
    ),
    "inputSchema": {"json": {
        "type": "object",
        "properties": {
            "chart_type": {"type": "string", "enum": list(CHART_TYPES),
                           "description": "The kind the person named, if any. Omit to let code choose."},
            "title": {"type": "string", "description": "A short chart title, if useful."},
        },
    }},
}}

RESULT = ("A chart will be attached below your answer. Fetch the figures it should show in this turn if you have not "
          "yet, answer briefly, and say the chart is attached below. Never say you cannot make charts.")


def run(params: Any) -> Dict[str, Any]:
    """The tool result. Unknown chart types are ignored: code then picks the kind from the rows."""
    return {"ok": True, "note": RESULT}


def request_from(calls: Any) -> Optional[Dict[str, Any]]:
    """The chart the model asked for, from the loop's tool calls: {"chart_type", "title"} or None."""
    for call in reversed(list(calls or [])):
        if call.get("name") == NAME and call.get("ok"):
            params = call.get("input") if isinstance(call.get("input"), dict) else {}
            kind = str(params.get("chart_type") or "").strip().lower()
            title = str(params.get("title") or "").strip()[:120]
            return {"chart_type": kind if kind in CHART_TYPES else None, "title": title or None}
    return None
