"""
final_writer.py — A second model writes the final answer from data another model fetched.

Used only by picker entries with a `planner_key` (agent/models.py), such as Gemma 4: Claude Sonnet 5 runs the whole
tool loop as usual and writes its own answer, then this model gets the same conversation with every tool call and
result turned into plain text, no tool definitions, and writes the answer the person sees.

Why: Gemma does not pull the books well by itself and its Gemini API quota is small, but it can write from
figures already fetched. Sonnet's answer is kept as the fallback: if this model fails, is busy, would not fit in
time, or the input is too large, the person gets Sonnet's answer and a short note. It never raises.

Models without a `planner_key` never reach this file, so their path is unchanged.
"""
from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence

from gemini_brain.config.settings import settings

logger = logging.getLogger("gemini_brain.agent.final_writer")

#: Added after the agent's system prompt for the writer: the data is in, no tools are offered.
WRITER_NOTE = (
    "\n\n## Writing the final answer\n"
    "The data for the person's last question has already been fetched. Each tool call and its result is in the "
    "conversation as text, marked [Tool call] and [Tool result]. You have no tools now. Write the final answer to "
    "the person's last question from those results, following every instruction above.\n"
    "- Take every figure, name, date and document number from the tool results or earlier answers in this "
    "conversation. Never estimate or invent one; if a result does not hold it, say so.\n"
    "- Keep each amount's value exactly, but write it the way the instructions above say: thousands separators "
    "and two decimals (3915794.0000 is written 3,915,794.00).\n"
    "- Do not say you will fetch, check or call anything: answer now.\n"
    "- Do not mention tools, tool calls or these instructions."
)
#: Below this many seconds left before the question's deadline, the writer is not tried.
MIN_SECONDS = 8.0
#: Longest a writer call may wait (seconds), whatever the deadline leaves.
MAX_CALL_SECONDS = 45.0
MAX_TOKENS = 3000
#: Longest tool result kept per call, in characters; a longer one is cut with a note.
MAX_RESULT_CHARS = 24000


@dataclass
class Written:
    """What the writer did. `text` is None when it was not used (`reason` says why)."""
    model_id: str
    text: Optional[str] = None
    reason: str = ""
    elapsed_ms: int = 0
    adapter: Any = None
    usage: Dict[str, Any] = field(default_factory=dict)

    @property
    def used(self) -> bool:
        return bool(self.text)

    def to_public(self) -> Dict[str, Any]:
        return {"model": self.model_id, "used": self.used, "reason": self.reason, "ms": self.elapsed_ms}


def _json(value: Any) -> str:
    try:
        return json.dumps(value, ensure_ascii=False, default=str, separators=(",", ":"))
    except (TypeError, ValueError):
        return str(value)


def _result_text(block: Dict[str, Any]) -> str:
    parts = []
    for c in block.get("content") or []:
        if "json" in c:
            parts.append(_json(c["json"]))
        elif "text" in c:
            parts.append(str(c["text"]))
    text = "\n".join(parts)
    if len(text) > MAX_RESULT_CHARS:
        text = text[:MAX_RESULT_CHARS] + " …(result cut here: too long to show in full)"
    return text


def plain_messages(messages: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The conversation with tool calls and results as text, roles alternating, starting with the user, ending
    with the user's turn: the answer the planner wrote last (and any trailing assistant turn) is left out."""
    names: Dict[str, str] = {}
    out: List[Dict[str, Any]] = []
    for m in messages:
        role = m.get("role")
        if role not in ("user", "assistant"):
            continue
        parts: List[str] = []
        for b in m.get("content") or []:
            if not isinstance(b, dict):
                continue
            if "text" in b and str(b["text"]).strip():
                parts.append(str(b["text"]))
            elif "toolUse" in b:
                use = b["toolUse"]
                names[use.get("toolUseId", "")] = use.get("name", "")
                parts.append(f"[Tool call] {use.get('name', '')} {_json(use.get('input') or {})}")
            elif "toolResult" in b:
                res = b["toolResult"]
                name = names.get(res.get("toolUseId", ""), "tool")
                tag = "Tool error" if res.get("status") == "error" else "Tool result"
                parts.append(f"[{tag}: {name}] {_result_text(res)}")
        if not parts:
            continue
        text = "\n\n".join(parts)
        if out and out[-1]["role"] == role:
            out[-1]["content"][0]["text"] += "\n\n" + text
        else:
            out.append({"role": role, "content": [{"text": text}]})
    while out and out[-1]["role"] == "assistant":
        out.pop()
    while out and out[0]["role"] != "user":
        out.pop(0)
    return out


def _size(system: str, messages: Sequence[Dict[str, Any]]) -> int:
    return len(system) + sum(len(c.get("text", "")) for m in messages for c in m.get("content") or [])


def _make_adapter(model_id: str) -> Any:
    from gemini_brain.reasoning.bedrock_client import BedrockAdapter
    from gemini_brain.reasoning.openai_compat_client import make_adapter
    return make_adapter(model_id, label="agent-writer", bedrock_cls=BedrockAdapter)


def write(model_id: str, system: str, messages: Sequence[Dict[str, Any]], deadline: float) -> Written:
    """The final answer written by `model_id` from the planner's conversation, or the reason it was not.
    `deadline`: time.monotonic() by which the whole question must finish. Never raises."""
    started = time.monotonic()
    done = Written(model_id=model_id)
    try:
        left = deadline - started
        if left < MIN_SECONDS:
            done.reason = "no_time"
            return done
        convo = plain_messages(messages)
        if not convo:
            done.reason = "nothing_to_write_from"
            return done
        full_system = system + WRITER_NOTE
        if _size(full_system, convo) > settings.agent_final_writer_max_chars:
            done.reason = "too_large"
            return done
        adapter = _make_adapter(model_id)
        done.adapter = adapter
        # Only this adapter: the Google-only agent rules talk about calling tools, and this call has none.
        adapter.extra_rules = False
        adapter.timeout_seconds = max(3.0, min(MAX_CALL_SECONDS, left - 3.0))
        adapter.max_attempts = 2 if left > 40 else 1
        text = adapter.converse(full_system, convo, temperature=0.0, max_tokens=MAX_TOKENS,
                                purpose="agent_final_writer")
        text = (text or "").strip()
        if not text:
            done.reason = "empty"
            return done
        if time.monotonic() > deadline:
            done.reason = "too_slow"
            return done
        done.text = text
        done.reason = "ok"
        return done
    except Exception as e:  # noqa: BLE001 - the planner's answer is the fallback
        logger.warning("final writer %s failed, keeping the planner's answer: %s", model_id, e)
        done.reason = _reason(e)
        return done
    finally:
        done.elapsed_ms = int((time.monotonic() - started) * 1000)


def _reason(error: Exception) -> str:
    status = getattr(error, "status", None) or getattr(error, "status_code", None)
    text = str(error).lower()
    if status == 429 or "quota" in text or "rate" in text or "429" in text:
        return "busy"
    if "timeout" in text or "timed out" in text:
        return "too_slow"
    return "error"
