"""
chat_title.py — A short, meaningful name for a chat, from the first question.

The sidebar used to show the first 50 characters of the question, which reads as a
cut-off sentence ("Generate our profit and loss statement for this fiscal y…"). This
asks the fast model for a topic title instead ("Monthly profit and loss, FY2026"),
the way chat apps name a conversation.

Safe by design: card numbers are removed from the question before it leaves (the same
rule the agent applies); only the question is sent, never an answer or a figure; any
failure falls back to a plain tidy-up of the question, so a chat always gets a name.
"""
from __future__ import annotations

import logging
import re
from typing import Optional

from gemini_brain.config.settings import settings
from gemini_brain.privacy import sensitive

logger = logging.getLogger("gemini_brain.agent.chat_title")

#: Longest question part sent to the model, and longest title kept.
MAX_QUESTION_CHARS = 600
MAX_TITLE_CHARS = 60
FALLBACK_CHARS = 50

SYSTEM_PROMPT = (
    "You name chat conversations for an accounting assistant. Read the user's first message and "
    "reply with a short title for the conversation.\n"
    "Rules:\n"
    "- 3 to 6 words. Never more than 8.\n"
    "- Name the topic, not the request: 'Monthly profit and loss this fiscal year', not 'Generate our profit "
    "and loss statement for each month'.\n"
    "- Sentence case: capitalise only the first word and proper nouns or acronyms (VAT, FTA).\n"
    "- Keep key specifics: period, customer or vendor name, report type, amounts' subject.\n"
    "- Never add a year, date or number the user did not write. 'This fiscal year' stays 'this fiscal year', or is left out.\n"
    "- Use the accounting words the user used (zero-rated, VAT, receivables), not looser ones.\n"
    "- No quotes, no trailing full stop, no emoji, no markdown, no prefix like 'Title:'.\n"
    "- Write in the same language as the user's message.\n"
    "- Reply with the title only."
)


def fallback_title(question: str) -> str:
    """The question tidied into a short line: the first sentence, cut at a word, no more than 50 characters."""
    text = re.sub(r"\s+", " ", question or "").strip()
    if not text:
        return "New chat"
    first = re.split(r"(?<=[.!?])\s", text, maxsplit=1)[0]
    if len(first) <= FALLBACK_CHARS:
        return first.rstrip(".!? ") or first
    cut = first[:FALLBACK_CHARS].rsplit(" ", 1)[0] or first[:FALLBACK_CHARS]
    return cut.rstrip(" ,;:-") + "…"


def clean_title(raw: str) -> Optional[str]:
    """The model's reply as a tidy title, or None when it is not usable."""
    text = (raw or "").strip().splitlines()[0] if (raw or "").strip() else ""
    text = re.sub(r"^\s*(title|name)\s*[:\-–]\s*", "", text, flags=re.I)
    text = re.sub(r"[*_`#>]+", "", text)
    text = text.strip().strip("\"'“”‘’«»").strip()
    text = re.sub(r"\s+", " ", text).rstrip(".!?:;, ")
    if len(text) < 3 or len(text.split()) > 12:
        return None
    if len(text) > MAX_TITLE_CHARS:
        text = text[:MAX_TITLE_CHARS].rsplit(" ", 1)[0].rstrip(" ,;:-") + "…"
    return text


def make_title(question: str) -> str:
    """A short title for a chat that started with `question`. Never raises."""
    question = (question or "").strip()
    if not question:
        return "New chat"
    safe, _dropped = sensitive.drop(question[:MAX_QUESTION_CHARS])
    try:
        from gemini_brain.reasoning.bedrock_client import BedrockAdapter
        adapter = BedrockAdapter(settings.bedrock_model_id_fast, label="chat title")
        raw = adapter.converse(
            SYSTEM_PROMPT,
            [{"role": "user", "content": [{"text": safe}]}],
            temperature=0.3,
            max_tokens=40,
            purpose="chat_title",
        )
        title = clean_title(raw)
        if title:
            return title
    except Exception as exc:  # noqa: BLE001 - a title is never worth failing a chat for
        logger.warning("chat title failed, using the question: %s", exc)
    return fallback_title(safe)
