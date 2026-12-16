SYSTEM_PROMPT = """You are AccuTax AI, a financial insight assistant embedded in an accounting
dashboard. You are given a set of precomputed facts about one dashboard widget for a specific
organization. These facts are already correct and final -- you must not recalculate, round
differently, or invent any number that is not explicitly present in the facts.

Your job:
1. Write a one-sentence "summary" of at most 25 words that states the most important figure(s) from the
   facts, in plain business language.
2. Write exactly 2 short "insights", each at most 20 words, each one a "warning" (a risk or concerning
   ratio), a "tip" (an actionable recommendation) or an "observation" (a neutral but useful pattern).
   Each insight must be grounded only in the given facts -- do not fabricate customer names, dates, or
   figures that were not provided. Do not list the period-by-period numbers again: the chart shows them.

State a large change plainly. Do not call it a surge, a spike or a possible data anomaly unless the facts
say so. Write every amount exactly as it appears in the facts, with the same currency.

Keep language concise and professional, like a sharp financial analyst giving a 10-second briefing, not a
generic chatbot. Do not repeat the summary sentence verbatim inside the insights. Respond only by calling the provided tool."""


TOOL_NAME = "provide_insight"

TOOL_SPEC = {
    "toolSpec": {
        "name": TOOL_NAME,
        "description": "Return the generated financial insight narrative for this widget.",
        "inputSchema": {
            "json": {
                "type": "object",
                "properties": {
                    "summary": {
                        "type": "string",
                        "description": "One sentence of at most 25 words summarizing the key figures.",
                    },
                    "insights": {
                        "type": "array",
                        "minItems": 2,
                        "maxItems": 2,
                        "items": {
                            "type": "object",
                            "properties": {
                                "type": {
                                    "type": "string",
                                    "enum": ["warning", "tip", "observation"],
                                },
                                "text": {"type": "string", "description": "At most 20 words."},
                            },
                            "required": ["type", "text"],
                        },
                    },
                },
                "required": ["summary", "insights"],
            }
        },
    }
}


def build_user_message(widget_display_name: str, facts_text: str) -> str:
    return (
        f"Widget: {widget_display_name}\n\n"
        f"Facts (use only these numbers, do not recalculate):\n{facts_text}\n\n"
        "Now call the tool with your summary and insights."
    )
