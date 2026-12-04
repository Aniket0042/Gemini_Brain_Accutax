"""
law.py — UAE VAT law questions go to the existing knowledge-base answer, not the tool loop.

The current answer path writes law answers in one model call from the FTA
sources (vat_kb.augment): same detector, same confident-match search, same
rules and prompt. In the replay it answered all 19 law questions correctly in
about 4 s, while the tool loop took 7–40 s and varied between runs. A question
about the organizations' own figures ("VAT payable per entity", "compare tax
payable") never takes this route.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

logger = logging.getLogger("gemini_brain.agent.law")

#: vat_kb.augment answers law questions for these question types; 6 is the knowledge answer.
KNOWLEDGE_TYPE = 6
#: Arabic letters. The FTA documents are searched in English, so an Arabic question goes to the tool loop, where the
#: model searches with an English question and answers in Arabic.
_ARABIC = re.compile(r"[\u0600-\u06FF]")

# Words that ask for the selected organizations' figures. "Company" and "our" stay out:
# law questions use them too ("A company leaves our VAT tax group").
_ABOUT_THE_ORGS = re.compile(
    r"\b(organi[sz]ations?|orgs?|entit(y|ies)|each|per|compare|comparison|rank\w*|across|highest|lowest)\b"
    r"|\btop\s+\d+\b",
    re.I,
)


@dataclass
class LawAnswer:
    answer: str
    usage: Dict[str, Any] = field(default_factory=dict)
    blocks: List[Dict[str, Any]] = field(default_factory=list)


#: The organization's own VAT figures or deadline: "our VAT position", "when is my next VAT return due", "my output VAT",
#: "how much VAT do we owe", "for the last 3 months". Set phrases only: law questions say "our" too ("a company leaves
#: our VAT tax group", "can we recover input VAT on ...").
_OWN_VAT_FIGURES = re.compile(
    r"\b(our|my)\s+(next\s+|current\s+|latest\s+|last\s+)?(vat|tax)\s+(position|returns?|payable|liabilit\w*|refund\w*|"
    r"figures?|bill|deadline)\b"
    r"|\b(our|my)\s+(output|input|net)\s+(vat|tax)\b"
    r"|\b(vat|tax)\b.{0,30}\b(do|does|did)\s+(we|i)\s+owe\b"
    r"|\bhow much (vat|tax)\b"
    r"|\blast\s+\d+\s+(days|weeks|months|quarters)\b",
    re.I | re.S,
)


def about_the_organizations(question: str) -> bool:
    return bool(_ABOUT_THE_ORGS.search(question or "") or _OWN_VAT_FIGURES.search(question or ""))


#: Added to the law prompt when the user turned on Brief answers.
BRIEF_LAW = ("\n\nBRIEF MODE: the user asked for a brief answer. Give the rule in at most 80 words: the direct "
             "answer and the key condition or figure, with citations. No step lists unless the question asks "
             "for steps.")


def _checked_citations(text: str, blocks: Any) -> tuple:
    """The answer with citation numbers that name no given source taken out; uncited answers are logged."""
    from gemini_brain.vat_kb.citations import enforce
    available = [s.get("n") for b in blocks or [] if isinstance(b, dict) and b.get("type") == "fta_sources"
                 for s in b.get("sources") or [] if s.get("n") is not None]
    if not available:
        return text, None
    text, report = enforce(text, available)
    if report["uncited"] or report["removed"]:
        from gemini_brain.agent import audit
        audit.event("law_answer_citations", route="law", uncited=report["uncited"], removed=report["removed"],
                    sources=len(available))
    return text, report


def answer(question: str, messages: List[Dict[str, Any]], brief: bool = False,
           model_id: Optional[str] = None) -> Optional[LawAnswer]:
    """The knowledge-base answer, or None when this is not a law question the knowledge base
    answers confidently (the tool loop then handles it). Never raises. `model_id`: instead of the knowledge
    base's own model (the lite model when the owner's AI for the month is used up)."""
    if about_the_organizations(question) or _ARABIC.search(question or ""):
        return None
    try:
        from gemini_brain.vat_kb.prompts import DIRECT_ANSWER_SYSTEM_PROMPT
        from gemini_brain.reasoning.bedrock_client import BedrockAdapter
        from gemini_brain.vat_kb.answer import tidy_answer
        from gemini_brain.vat_kb.augment import augment

        vat = augment(question, KNOWLEDGE_TYPE, DIRECT_ANSWER_SYSTEM_PROMPT)
        if not vat.model_id:
            return None
        system = vat.system + BRIEF_LAW if brief and isinstance(vat.system, str) else vat.system
        from gemini_brain.reasoning.openai_compat_client import make_adapter
        adapter = make_adapter(model_id or vat.model_id, label="agent-law", bedrock_cls=BedrockAdapter)
        text = adapter.converse(system, messages, max_tokens=vat.max_tokens, purpose="agent_law")
        answer_text, report = _checked_citations(tidy_answer(text or ""), vat.blocks)
        return LawAnswer(answer=answer_text, usage=adapter.get_token_usage(), blocks=vat.blocks)
    except Exception as e:  # noqa: BLE001 - the tool loop still answers
        logger.warning("agent law route failed, using the tool loop: %s", e)
        return None
