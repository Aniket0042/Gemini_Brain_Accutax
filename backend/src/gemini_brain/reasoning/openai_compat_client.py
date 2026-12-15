"""
openai_compat_client.py — models behind an OpenAI-style chat API (Google's Gemini API first: Gemma 4, Gemini 4).

The agent speaks Bedrock Converse. This adapter takes the same Converse-shaped system blocks, messages and tool specs,
sends them as an OpenAI-style chat completion, and gives back a Converse-shaped response. So the agent loop, its tools,
the PII masking and the verifier work unchanged, and the Claude models keep their own path (BedrockAdapter), untouched.

A model is routed here by its id: "gemini-api/<model>" (for example "gemini-api/gemma-4-26b-a4b-it"). Every other id
stays on Bedrock (see `is_openai_compat`).

What this adapter adds that Bedrock does not need:
- Gemini-only system instructions (agent/prompt_gemini.py), appended here so the Claude prompts never change.
- Gemini 3+ "thought signatures": a tool call carries an opaque `extra_content` that must be sent back with it on the
  next call. It is kept by tool call id (`_EXTRAS`), because the agent keeps only Converse toolUse blocks.
- Retries on 429 / 500 / 503 (busy or rate limited) with a short backoff.

Usage, cost, LLM traces and the usage ledger go through BedrockAdapter's own counters (this class inherits them).
"""
from __future__ import annotations

import json
import logging
import re
import secrets
import threading
import time
from collections import OrderedDict
from typing import Any, Dict, Generator, List, Optional, Tuple, Union

import httpx

from gemini_brain.config.settings import settings
from gemini_brain.reasoning.bedrock_client import BedrockAdapter, _inspect_outbound

logger = logging.getLogger(__name__)

#: Model ids with this prefix are sent to Google's Gemini API (OpenAI-compatible endpoint).
GEMINI_API_PREFIX = "gemini-api/"
#: Model ids with this prefix are sent to OpenRouter (NVIDIA Nemotron); the rest of the id is OpenRouter's model id.
OPENROUTER_PREFIX = "openrouter/"
_PREFIXES = (GEMINI_API_PREFIX, OPENROUTER_PREFIX)
_RETRY_STATUS = {429, 500, 502, 503, 504}
_STOP_REASONS = {"tool_calls": "tool_use", "function_call": "tool_use", "length": "max_tokens",
                 "stop": "end_turn", "content_filter": "content_filtered"}
#: Provider extras of recent tool calls (thought signatures), by tool call id. Bounded: old ones are dropped.
_EXTRAS: "OrderedDict[str, Any]" = OrderedDict()
_EXTRAS_MAX = 5000
_extras_lock = threading.Lock()
#: Reasoning some models (Gemma 4) write into the reply text; the user must never see it.
_THOUGHT = re.compile(r"<(thought|thinking|think)>.*?</\1>\s*", re.S | re.I)
_OPEN_THOUGHT = re.compile(r"^\s*<(thought|thinking|think)>.*", re.S | re.I)


def strip_thoughts(text: str) -> str:
    """The reply without the model's reasoning blocks (an unclosed one at the start is dropped whole)."""
    out = _THOUGHT.sub("", text or "")
    return _OPEN_THOUGHT.sub("", out).strip()


def is_openai_compat(model_id: Optional[str]) -> bool:
    """Whether this model id goes through this adapter rather than Bedrock."""
    return str(model_id or "").startswith(_PREFIXES)


def is_openrouter(model_id: Optional[str]) -> bool:
    return str(model_id or "").startswith(OPENROUTER_PREFIX)


class ProviderError(RuntimeError):
    """The provider refused or failed the call (after retries)."""

    def __init__(self, status: int, message: str):
        super().__init__(f"{status}: {message}")
        self.status = status


def _keep_extra(call_id: str, extra: Any) -> None:
    with _extras_lock:
        _EXTRAS[call_id] = extra
        _EXTRAS.move_to_end(call_id)
        while len(_EXTRAS) > _EXTRAS_MAX:
            _EXTRAS.popitem(last=False)


def _extra_for(call_id: str) -> Any:
    with _extras_lock:
        return _EXTRAS.get(call_id)


# ── Converse -> OpenAI ───────────────────────────────────────────────────────

def _system_text(system: Union[str, List[Dict[str, Any]]]) -> str:
    if isinstance(system, str):
        return system
    return "\n\n".join(b["text"] for b in system or [] if isinstance(b, dict) and b.get("text"))


def _tool_result_text(result: Dict[str, Any]) -> str:
    parts = []
    for c in result.get("content") or []:
        if "json" in c:
            parts.append(json.dumps(c["json"], ensure_ascii=False, default=str))
        elif "text" in c:
            parts.append(str(c["text"]))
    text = "\n".join(parts) if parts else "{}"
    if result.get("status") == "error":
        text = f"ERROR: {text}"
    return text


def to_openai_messages(system: Union[str, List[Dict[str, Any]]], messages: List[Dict[str, Any]],
                       addendum: str = "") -> List[Dict[str, Any]]:
    """Converse system + messages as OpenAI chat messages. A user turn holding tool results becomes one `tool`
    message per result (right after the assistant's tool calls), then any text of that turn as a user message."""
    out: List[Dict[str, Any]] = []
    sys_text = _system_text(system) + (addendum or "")
    if sys_text:
        out.append({"role": "system", "content": sys_text})
    for m in messages or []:
        blocks = m.get("content") or []
        if m.get("role") == "assistant":
            text = "\n".join(b["text"] for b in blocks if "text" in b and b["text"])
            calls = []
            for b in blocks:
                use = b.get("toolUse")
                if not use:
                    continue
                call: Dict[str, Any] = {"id": use["toolUseId"], "type": "function",
                                        "function": {"name": use.get("name", ""),
                                                     "arguments": json.dumps(use.get("input") or {}, ensure_ascii=False,
                                                                             default=str)}}
                extra = _extra_for(use["toolUseId"])
                if extra is not None:
                    call["extra_content"] = extra
                calls.append(call)
            msg: Dict[str, Any] = {"role": "assistant", "content": text or None}
            if calls:
                msg["tool_calls"] = calls
            elif not text:
                msg["content"] = "(empty)"
            out.append(msg)
            continue
        texts = []
        for b in blocks:
            if "toolResult" in b:
                r = b["toolResult"]
                out.append({"role": "tool", "tool_call_id": r.get("toolUseId", ""), "content": _tool_result_text(r)})
            elif "text" in b and b["text"]:
                texts.append(b["text"])
        if texts:
            out.append({"role": "user", "content": "\n\n".join(texts)})
    return out


def to_openai_tools(tools: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    out = []
    for t in tools or []:
        spec = t.get("toolSpec") if isinstance(t, dict) else None
        if not spec:
            continue  # cache points and anything else Converse-only
        out.append({"type": "function", "function": {
            "name": spec["name"], "description": spec.get("description", ""),
            "parameters": (spec.get("inputSchema") or {}).get("json") or {"type": "object", "properties": {}}}})
    return out


# ── OpenAI -> Converse ───────────────────────────────────────────────────────

def _parse_arguments(raw: Any) -> Dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    try:
        value = json.loads(raw or "{}")
        return value if isinstance(value, dict) else {"value": value}
    except (TypeError, ValueError):
        return {"_unparsed_arguments": str(raw)}


def to_converse_response(data: Dict[str, Any], reasoning_in_completion: bool = False) -> Dict[str, Any]:
    choice = (data.get("choices") or [{}])[0]
    msg = choice.get("message") or {}
    content: List[Dict[str, Any]] = []
    text = msg.get("content")
    if isinstance(text, list):  # some providers return content parts
        text = "".join(p.get("text", "") for p in text if isinstance(p, dict))
    text = strip_thoughts(text) if text else text
    if text:
        content.append({"text": text})
    for call in msg.get("tool_calls") or []:
        fn = call.get("function") or {}
        call_id = call.get("id") or f"call_{secrets.token_hex(8)}"
        if call.get("extra_content") is not None:
            _keep_extra(call_id, call["extra_content"])
        content.append({"toolUse": {"toolUseId": call_id, "name": fn.get("name", ""),
                                    "input": _parse_arguments(fn.get("arguments"))}})
    finish = choice.get("finish_reason") or "stop"
    stop = "tool_use" if any("toolUse" in b for b in content) else _STOP_REASONS.get(finish, "end_turn")
    return {"output": {"message": {"role": "assistant", "content": content}}, "stopReason": stop,
            "usage": converse_usage(data.get("usage") or {}, reasoning_in_completion)}


def converse_usage(usage: Dict[str, Any], reasoning_in_completion: bool = False) -> Dict[str, Any]:
    """Converse-shaped usage from an OpenAI-style usage object.

    Two things the plain prompt/completion counts hide on Google models:
    - Cached input: `prompt_tokens` includes the tokens served from Google's implicit cache
      (`prompt_tokens_details.cached_tokens`). They are split out as cacheReadInputTokens, so they are priced
      as cache reads and the logs show whether caching works.
    - Thinking: hidden reasoning tokens are billed as output but are not in `completion_tokens`. They are the
      gap `total_tokens - prompt_tokens - completion_tokens` (or `completion_tokens_details.reasoning_tokens`),
      and are added to outputTokens.
    OpenRouter already counts reasoning inside `completion_tokens` (`reasoning_in_completion`), so it is not added
    a second time there.
    """
    prompt = int(usage.get("prompt_tokens") or 0)
    completion = int(usage.get("completion_tokens") or 0)
    total = int(usage.get("total_tokens") or 0)
    cached = min(prompt, int((usage.get("prompt_tokens_details") or {}).get("cached_tokens") or 0))
    reasoning = int((usage.get("completion_tokens_details") or {}).get("reasoning_tokens") or 0)
    if not reasoning and total > prompt + completion:
        reasoning = total - prompt - completion
    out = completion if reasoning_in_completion else completion + reasoning
    inp = prompt - cached
    result: Dict[str, Any] = {"inputTokens": inp, "outputTokens": out, "totalTokens": inp + cached + out}
    if cached:
        result["cacheReadInputTokens"] = cached
    if reasoning:
        result["thinkingTokens"] = reasoning
    return result


def _effort_for(api_model: str, label: str) -> str:
    """The `reasoning_effort` to send, or "" to send none (the model's own default).

    Only Gemini models take it. The planner (the call that picks tools) and the writer (the call that writes the
    answer from tool results) can differ: the planner needs little thinking, the writer's answer is checked later.
    """
    if not str(api_model or "").lower().startswith("gemini"):
        return ""
    writer = str(label or "").endswith(("-writer", "-answer"))
    value = settings.gemini_effort_writer if writer else settings.gemini_effort_planner
    value = (value or "").strip().lower()
    return value if value in ("none", "minimal", "low", "medium", "high") else ""


# ── Adapter ──────────────────────────────────────────────────────────────────

class OpenAICompatAdapter(BedrockAdapter):
    """Same interface as BedrockAdapter (converse, converse_with_tools, converse_stream, get_token_usage)."""

    def __init__(self, model_id: str, label: str = "", client: Optional[httpx.Client] = None):
        super().__init__(model_id, label=label)
        self.openrouter = is_openrouter(model_id)
        prefix = next((p for p in _PREFIXES if model_id.startswith(p)), "")
        self.api_model = model_id[len(prefix):]
        self._client = client
        #: Per-adapter overrides, used by the final writer (agent/final_writer.py); None/True keep the defaults.
        self.extra_rules = True
        self.timeout_seconds: Optional[float] = None
        self.max_attempts: Optional[int] = None

    # The system prompt goes as it is: no cache points here.
    def _build_system_array(self, system_prompt: Union[str, List[Dict[str, Any]]]) -> List[Dict[str, Any]]:
        if isinstance(system_prompt, list):
            return [b for b in system_prompt if isinstance(b, dict) and "cachePoint" not in b]
        return [{"text": system_prompt}]

    def _addendum(self) -> str:
        if not self.extra_rules:
            return ""
        from gemini_brain.agent.prompt_gemini import addendum_for
        return addendum_for(self.api_model)

    def _post(self, body: Dict[str, Any]) -> Dict[str, Any]:
        if self.openrouter:
            key, key_name = settings.openrouter_api_key, "OPENROUTER_API_KEY"
            base, tries, timeout = (settings.openrouter_base_url, settings.openrouter_max_attempts,
                                    settings.openrouter_timeout_seconds)
        else:
            key, key_name = settings.gemini_api_key, "GEMINI_API_KEY"
            base, tries, timeout = (settings.gemini_openai_base_url, settings.gemini_max_attempts,
                                    settings.gemini_timeout_seconds)
        if not key:
            raise ProviderError(401, f"{key_name} is not set")
        url = base.rstrip("/") + "/chat/completions"
        headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}
        if self.openrouter:
            headers["X-Title"] = "Accutax Assistant"
        attempts = max(1, self.max_attempts or tries)
        delay = 1.0
        last: Optional[ProviderError] = None
        client = self._client or httpx.Client(timeout=self.timeout_seconds or timeout)
        try:
            for attempt in range(attempts):
                try:
                    resp = client.post(url, headers=headers, json=body)
                except httpx.HTTPError as e:
                    last = ProviderError(0, f"{type(e).__name__}: {e}")
                else:
                    status = resp.status_code
                    if status == 200:
                        data = resp.json()
                        # OpenRouter can answer 200 with an error body when the upstream provider fails.
                        err = data.get("error") if isinstance(data, dict) else None
                        if not err or data.get("choices"):
                            return data
                        raw = str(err.get("code") or "") if isinstance(err, dict) else ""
                        status = int(raw) if raw.isdigit() else 502
                        last = ProviderError(status, str(err.get("message") if isinstance(err, dict) else err)[:300])
                    else:
                        last = ProviderError(status, _error_message(resp))
                    if status not in _RETRY_STATUS:
                        raise last
                if attempt + 1 < attempts:
                    logger.warning("%s: %s, retry %d/%d in %.0fs", self.model_id, last, attempt + 1, attempts - 1, delay)
                    time.sleep(delay)
                    delay *= 2
            raise last  # type: ignore[misc]
        finally:
            if self._client is None:
                client.close()

    def _complete(self, system: Any, messages: List[Dict[str, Any]], tools: Optional[List[Dict[str, Any]]],
                  max_tokens: int, temperature: float, purpose: str,
                  tool_choice: Optional[str] = None) -> Dict[str, Any]:
        system = self._build_system_array(system)
        system, messages = _inspect_outbound(self.model_id, self.label, purpose, system, messages)
        if self.api_model.lower().startswith("gemini") and settings.gemini_output_cap:
            # Gemini counts its hidden thinking against max_tokens, so the agent's 3,000 cuts answers off mid-table.
            max_tokens = max(int(max_tokens), int(settings.gemini_output_cap))
        if self.openrouter and settings.openrouter_output_cap:
            max_tokens = max(int(max_tokens), int(settings.openrouter_output_cap))
        body: Dict[str, Any] = {
            "model": self.api_model,
            "messages": to_openai_messages(system, messages, self._addendum()),
            "max_tokens": int(max_tokens),
            "temperature": float(temperature),
        }
        effort = _effort_for(self.api_model, self.label)
        if effort:
            body["reasoning_effort"] = effort
        if self.openrouter:
            reasoning: Dict[str, Any] = {"exclude": True}  # the model's reasoning text never reaches the answer
            or_effort = (settings.openrouter_reasoning_effort or "").strip().lower()
            if or_effort in ("minimal", "low", "medium", "high"):
                reasoning["effort"] = or_effort
            body["reasoning"] = reasoning
            if settings.openrouter_deny_data_collection:
                body["provider"] = {"data_collection": "deny"}
        oa_tools = to_openai_tools(tools or [])
        if oa_tools:
            body["tools"] = oa_tools
            if tool_choice:
                body["tool_choice"] = {"type": "function", "function": {"name": tool_choice}}
        call_usage: Dict[str, Any] = {}
        t0 = time.perf_counter()
        try:
            resp = to_converse_response(self._post(body), reasoning_in_completion=self.openrouter)
            call_usage.update(resp["usage"])
            self._track_usage(resp["usage"])
            return resp
        finally:
            self._record_trace(purpose, call_usage, t0)

    def converse(self, system_prompt: Union[str, List[Dict[str, Any]]], messages: List[Dict[str, Any]],
                 temperature: float = 0.0, max_tokens: int = settings.bedrock_max_tokens, purpose: str = "") -> str:
        resp = self._complete(system_prompt, messages, None, max_tokens, temperature, purpose)
        return "\n".join(b["text"] for b in resp["output"]["message"]["content"] if "text" in b)

    def converse_stream(self, system_prompt: Union[str, List[Dict[str, Any]]], messages: List[Dict[str, Any]],
                        temperature: float = 0.0, max_tokens: int = settings.bedrock_max_tokens,
                        purpose: str = "") -> Generator[str, None, None]:
        """Not streamed: the whole answer comes as one piece."""
        text = self.converse(system_prompt, messages, temperature=temperature, max_tokens=max_tokens, purpose=purpose)
        if text:
            yield text

    def converse_with_tools(self, system_prompt: Union[str, List[Dict[str, Any]]], messages: List[Dict[str, Any]],
                            tools: List[Dict[str, Any]], temperature: float = 0.0,
                            max_tokens: int = settings.bedrock_max_tokens, purpose: str = "",
                            tool_choice: Optional[str] = None) -> Dict[str, Any]:
        return self._complete(system_prompt, messages, tools, max_tokens, temperature, purpose, tool_choice)


def _error_message(resp: httpx.Response) -> str:
    try:
        data = resp.json()
        if isinstance(data, list) and data:
            data = data[0]
        err = data.get("error") if isinstance(data, dict) else None
        if isinstance(err, dict):
            return str(err.get("message") or err)[:300]
    except ValueError:
        pass
    return resp.text[:300]


def make_adapter(model_id: str, label: str = "", bedrock_cls: Any = BedrockAdapter) -> Any:
    """The adapter for a model id: this one for "gemini-api/..." ids, `bedrock_cls` (BedrockAdapter) for all others."""
    if is_openai_compat(model_id):
        return OpenAICompatAdapter(model_id, label=label)
    return bedrock_cls(model_id, label=label)


__all__: Tuple[str, ...] = ("GEMINI_API_PREFIX", "OPENROUTER_PREFIX", "OpenAICompatAdapter", "ProviderError",
                            "is_openai_compat", "is_openrouter",
                            "make_adapter", "to_converse_response", "to_openai_messages", "to_openai_tools")
