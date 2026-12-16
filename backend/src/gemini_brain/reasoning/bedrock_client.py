"""
bedrock_client.py — AWS Bedrock client singleton and BedrockAdapter wrapper.

Combines bedrock_adapter.py and bedrock_client.py into a single, clean module.
Tracks tokens per adapter instance, implements exponential backoff on throttling,
supports Bedrock prompt caching (cachePoint), and handles cross-region inference profiles.
"""
from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
from typing import Any, Dict, Generator, List, Optional, Tuple, Union

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

from gemini_brain.config.constants import (
    CACHE_SUPPORTED_MODELS,
    CROSS_REGION_PREFIXES,
    PASS_THROUGH_TOOL_CONFIG,
)
from gemini_brain.config.pricing import bedrock_price_for_model
from gemini_brain.config.settings import settings

logger = logging.getLogger("gemini_brain.reasoning.bedrock_client")

# Newer Claude models on Bedrock reject `temperature` ("temperature is deprecated for this model"), and so do
# OpenAI's GPT-5 models ("This model doesn't support the temperature field").
_NO_TEMPERATURE = re.compile(r"claude-(sonnet|opus|haiku)-[5-9]|claude-fable|openai\.gpt-5", re.I)


def _inference_config(model_id: str, max_tokens: int, temperature: float) -> Dict[str, Any]:
    if _NO_TEMPERATURE.search(model_id or ""):
        return {"maxTokens": max_tokens}
    return {"maxTokens": max_tokens, "temperature": temperature}

# ── Singleton boto3 Bedrock client ───────────────────────────────────────────
_client_lock = threading.Lock()
_bedrock_client: Optional[Any] = None
#: Clients for models that live in another region than BEDROCK_REGION, by region.
_regional_clients: Dict[str, Any] = {}


def region_for(model_id: Optional[str]) -> str:
    """The region a model is called in when it is not BEDROCK_REGION ("" = the default region).
    NVIDIA models on Bedrock ("nvidia.*") use BEDROCK_NEMOTRON_REGION."""
    if str(model_id or "").startswith("nvidia.") and settings.bedrock_nemotron_region != settings.bedrock_region:
        return settings.bedrock_nemotron_region
    return ""


def _client_for(model_id: Optional[str]) -> Any:
    region = region_for(model_id)
    return get_bedrock_client(region) if region else get_bedrock_client()


_long_client: Optional[Any] = None


def get_long_read_client(region: str = "") -> Any:
    """A Bedrock client that waits UPLOAD_READ_TIMEOUT_SECONDS for an answer, for reading uploaded
    documents: a 20-page file takes longer than the shared client's 45 s."""
    global _long_client
    if _long_client is None:
        with _client_lock:
            if _long_client is None:
                _long_client = boto3.client(
                    "bedrock-runtime",
                    region_name=region or settings.bedrock_region,
                    config=Config(
                        connect_timeout=settings.bedrock_connect_timeout_seconds,
                        read_timeout=settings.upload_read_timeout_seconds,
                        retries={"max_attempts": settings.bedrock_max_attempts, "mode": "standard"},
                    ),
                )
    return _long_client


def get_bedrock_client(region: str = "") -> Any:
    """Return lazy singleton boto3 bedrock-runtime client."""
    global _bedrock_client
    r = region or settings.bedrock_region
    if region and region != settings.bedrock_region:
        with _client_lock:
            if region not in _regional_clients:
                _regional_clients[region] = boto3.client(
                    "bedrock-runtime",
                    region_name=region,
                    config=Config(
                        connect_timeout=settings.bedrock_connect_timeout_seconds,
                        read_timeout=settings.bedrock_read_timeout_seconds,
                        retries={"max_attempts": settings.bedrock_max_attempts, "mode": "standard"},
                    ),
                )
            return _regional_clients[region]
    if _bedrock_client is None:
        with _client_lock:
            if _bedrock_client is None:
                # boto3's defaults (60 s read timeout, up to 5 legacy-mode attempts)
                # let one stuck call hold a request for minutes.
                _bedrock_client = boto3.client(
                    "bedrock-runtime",
                    region_name=r,
                    config=Config(
                        connect_timeout=settings.bedrock_connect_timeout_seconds,
                        read_timeout=settings.bedrock_read_timeout_seconds,
                        retries={"max_attempts": settings.bedrock_max_attempts, "mode": "standard"},
                    ),
                )
    return _bedrock_client


def retry_with_backoff(func: Any, max_retries: int = 3, initial_delay: float = 1.0) -> Any:
    """Retry func with exponential backoff on AWS ThrottlingException."""
    for attempt in range(max_retries):
        try:
            return func()
        except ClientError as e:
            error_code = e.response.get("Error", {}).get("Code", "")
            if error_code == "ThrottlingException" and attempt < max_retries - 1:
                delay = initial_delay * (2 ** attempt)
                logger.warning(
                    "Bedrock throttled (attempt %d/%d), retrying in %.1fs...",
                    attempt + 1,
                    max_retries,
                    delay,
                )
                time.sleep(delay)
            else:
                raise


def extract_tool_calls(response: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Pull toolUse blocks out of a Bedrock Converse response dict."""
    content = response.get("output", {}).get("message", {}).get("content", [])
    return [b["toolUse"] for b in content if "toolUse" in b]


def extract_text(response: Dict[str, Any]) -> str:
    """Pull all text blocks from a Bedrock Converse response dict."""
    content = response.get("output", {}).get("message", {}).get("content", [])
    return "\n".join(b["text"] for b in content if "text" in b)


def _extract_text_with_passthrough_fallback(content: List[Dict[str, Any]]) -> str:
    """Pull text blocks from Converse content, falling back to whatever tool
    call the model made if it answered via `toolUse` instead of plain text.

    Cross-region model IDs always carry PASS_THROUGH_TOOL_CONFIG (see
    _call() below) even though its description tells the model never to call
    it. Claude sometimes calls it anyway — especially for JSON-shaped answers
    like intent classification — and puts the real answer in `input.note`
    instead of a text block, which the plain text-block join otherwise misses
    entirely (empty string despite real output tokens spent).

    A second, related case: when the system prompt itself documents a catalog
    of real tool names (e.g. the endpoint router's tool list), Claude can call
    `toolUse` with one of *those* names and real parameters — e.g.
    {"name": "purchases_by_vendor", "input": {"period": "2025"}} — even though
    only "passthrough" was actually declared via toolConfig. That's a better
    answer than the passthrough note, not a malformed one: re-serialize it as
    {"name":..., "parameters":...} JSON, the exact shape callers like
    parse_function_call() already know how to parse.
    """
    text = "\n".join(b["text"] for b in content if "text" in b)
    if text:
        return text
    for b in content:
        tool_use = b.get("toolUse")
        if not tool_use:
            continue
        name = tool_use.get("name")
        tool_input = tool_use.get("input") or {}
        if name == "passthrough":
            note = tool_input.get("note")
            if note:
                return str(note)
            continue
        return json.dumps({"name": name, "parameters": tool_input})
    return text


# ── BedrockAdapter class ─────────────────────────────────────────────────────

def _cache_refused(err: str) -> bool:
    """Bedrock refused a cache point ("cachePoint is not supported", "did not allow prompt caching")."""
    return "cachepoint" in err or "cache_point" in err or "prompt caching" in err


def _without_cache_points(blocks: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The same system or tool blocks without cache points (never an empty text block in their place)."""
    return [b for b in blocks or [] if not (isinstance(b, dict) and "cachePoint" in b)]


def _inspect_outbound(model_id: str, label: str, purpose: str, system: Any,
                      messages: List[Dict[str, Any]]) -> Tuple[Any, List[Dict[str, Any]]]:
    """PII sentinel, the last check before a call leaves: returns the system prompt and messages to send.

    PII_SENTINEL=report logs the personal data the call carries. PII_SENTINEL=strict (with PII_MODE=on) also hides
    any it finds behind the request's placeholders before the call goes, and logs what it hid. Never blocks and
    never raises: if the check itself fails, the call goes as it was and the failure is logged."""
    try:
        from gemini_brain.privacy import sentinel
        system, messages, caught = sentinel.enforce(system, messages)
        sentinel.inspect(model_id=model_id, label=label, purpose=purpose, system=system, messages=messages,
                         extra={"strict_hid": caught} if caught else None)
    except Exception as e:  # noqa: BLE001 - the call goes on
        logger.warning("PII sentinel failed for %s: %s", model_id, e)
    return system, messages


class BedrockAdapter:
    """LLM adapter for any AWS Bedrock Claude model.

    Tracks token usage per instance and implements prompt caching where supported.
    """

    #: Model ids that refused a cache point in this process: caching stays on for every other model.
    _no_cache_models: set = set()

    def __init__(self, model_id: str, label: str = "", client_factory: Optional[Any] = None):
        self.model_id = model_id
        self.label = label or model_id
        #: Returns the boto3 client for converse_with_tools; None = the shared client.
        self._client_factory = client_factory
        self._input_tokens = 0
        self._output_tokens = 0
        self._calls = 0
        self._cache_read_tokens = 0
        self._cache_write_tokens = 0
        self._largest_context = 0

    def _stop_caching(self) -> None:
        BedrockAdapter._no_cache_models.add(self.model_id)
        logger.warning("Prompt caching not supported for %s — continuing without it for this model", self.model_id)

    def reset_tokens(self) -> None:
        """Reset internal token counters."""
        self._input_tokens = 0
        self._output_tokens = 0
        self._calls = 0
        self._cache_read_tokens = 0
        self._cache_write_tokens = 0
        self._largest_context = 0

    def _build_system_array(self, system_prompt: Union[str, List[Dict[str, Any]]]) -> List[Dict[str, Any]]:
        """Build Bedrock system array with optional cachePoint block."""
        if isinstance(system_prompt, list):
            return system_prompt
        supports = (
            self.model_id not in BedrockAdapter._no_cache_models
            and any(m in self.model_id.lower() for m in CACHE_SUPPORTED_MODELS)
            and not any(self.model_id.startswith(p) for p in CROSS_REGION_PREFIXES)
        )
        if supports:
            return [
                {"text": system_prompt},
                {"cachePoint": {"type": "default"}},
            ]
        return [{"text": system_prompt}]

    def _track_usage(self, usage: Dict[str, Any]) -> None:
        # Tokens one call held in the model's context window: its whole prompt (cached or not) and its output.
        held = sum(int(usage.get(k) or 0) for k in
                   ("inputTokens", "cacheReadInputTokens", "cacheWriteInputTokens", "outputTokens"))
        self._largest_context = max(getattr(self, "_largest_context", 0), held)
        self._input_tokens += usage.get("inputTokens") or 0
        self._output_tokens += usage.get("outputTokens") or 0
        self._cache_read_tokens += usage.get("cacheReadInputTokens") or 0
        self._cache_write_tokens += usage.get("cacheWriteInputTokens") or 0
        self._calls += 1

    def converse(
        self,
        system_prompt: Union[str, List[Dict[str, Any]]],
        messages: List[Dict[str, Any]],
        temperature: float = 0.0,
        max_tokens: int = settings.bedrock_max_tokens,
        purpose: str = "",
    ) -> str:
        """Text-in / text-out call (no tool calling).

        `purpose` (e.g. "classify_intent", "narration", "direct_answer") is
        optional call-site metadata recorded into the per-request LLM trace
        (see observability/llm_tracer.py, SHOW_LLM_TRACES) alongside model,
        tokens and duration — it does not affect the call itself.
        """
        system = self._build_system_array(system_prompt)
        call_usage: Dict[str, Any] = {}
        system, messages = _inspect_outbound(self.model_id, self.label, purpose, system, messages)

        def _call():
            client = _client_for(self.model_id)
            kwargs: Dict[str, Any] = dict(
                modelId=self.model_id,
                system=system,
                messages=messages,
                inferenceConfig=_inference_config(self.model_id, max_tokens, temperature),
            )
            if any(self.model_id.startswith(p) for p in CROSS_REGION_PREFIXES):
                kwargs["toolConfig"] = PASS_THROUGH_TOOL_CONFIG
            resp = client.converse(**kwargs)
            usage = resp.get("usage", {})
            call_usage.update(usage)
            self._track_usage(usage)
            content = resp.get("output", {}).get("message", {}).get("content", [])
            return _extract_text_with_passthrough_fallback(content)

        t0 = time.perf_counter()
        try:
            try:
                return retry_with_backoff(_call)
            except Exception as e:
                err = str(e).lower()
                if _cache_refused(err):
                    self._stop_caching()
                    system[:] = _without_cache_points(system)
                    return retry_with_backoff(_call)
                raise
        finally:
            self._record_trace(purpose, call_usage, t0)

    def _record_trace(self, purpose: str, usage: Dict[str, Any], t0: float) -> None:
        """Best-effort LLM trace write — never lets tracing break a real call. Also meters the call (usage ledger)."""
        _meter(self.model_id, self.label, purpose, usage)
        try:
            from gemini_brain.observability.llm_tracer import record_llm_trace
            record_llm_trace(
                model_id=self.model_id,
                label=self.label,
                purpose=purpose,
                input_tokens=usage.get("inputTokens", 0),
                output_tokens=usage.get("outputTokens", 0),
                duration_ms=(time.perf_counter() - t0) * 1000,
            )
        except Exception as e:
            logger.warning("LLM trace recording failed for %s: %s", self.model_id, e)

    def converse_stream(
        self,
        system_prompt: Union[str, List[Dict[str, Any]]],
        messages: List[Dict[str, Any]],
        temperature: float = 0.0,
        max_tokens: int = settings.bedrock_max_tokens,
        purpose: str = "",
    ) -> Generator[str, None, None]:
        """Stream text tokens using Bedrock converse_stream API."""
        system = self._build_system_array(system_prompt)
        system, messages = _inspect_outbound(self.model_id, self.label, purpose, system, messages)
        client = _client_for(self.model_id)
        kwargs: Dict[str, Any] = dict(
            modelId=self.model_id,
            system=system,
            messages=messages,
            inferenceConfig=_inference_config(self.model_id, max_tokens, temperature),
        )
        if any(self.model_id.startswith(p) for p in CROSS_REGION_PREFIXES):
            kwargs["toolConfig"] = PASS_THROUGH_TOOL_CONFIG

        t0 = time.perf_counter()
        call_usage: Dict[str, Any] = {}
        try:
            try:
                resp = client.converse_stream(**kwargs)
            except Exception as e:
                err = str(e).lower()
                if _cache_refused(err):
                    self._stop_caching()
                    kwargs["system"] = _without_cache_points(kwargs["system"])
                    resp = client.converse_stream(**kwargs)
                else:
                    raise

            stream = resp.get("stream")
            if stream:
                for event in stream:
                    if "contentBlockDelta" in event:
                        delta = event["contentBlockDelta"].get("delta", {})
                        if "text" in delta:
                            yield delta["text"]
                    elif "metadata" in event:
                        usage = event["metadata"].get("usage", {})
                        call_usage.update(usage)
                        self._track_usage(usage)
        finally:
            self._record_trace(purpose, call_usage, t0)

    def converse_with_tools(
        self,
        system_prompt: Union[str, List[Dict[str, Any]]],
        messages: List[Dict[str, Any]],
        tools: List[Dict[str, Any]],
        temperature: float = 0.0,
        max_tokens: int = settings.bedrock_max_tokens,
        purpose: str = "",
        tool_choice: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Tool-calling Converse call. Returns Bedrock-native response dict.

        `tool_choice` names a tool the model must call (its input is then always valid JSON for that
        tool's schema). See `converse()` above for what `purpose` does.
        """
        system = self._build_system_array(system_prompt)
        tools = list(tools or [])
        call_usage: Dict[str, Any] = {}
        system, messages = _inspect_outbound(self.model_id, self.label, purpose, system, messages)

        def _call():
            client = self._client_factory() if self._client_factory else _client_for(self.model_id)
            kwargs: Dict[str, Any] = dict(
                modelId=self.model_id,
                system=system,
                messages=messages,
                inferenceConfig=_inference_config(self.model_id, max_tokens, temperature),
            )
            if tools:
                kwargs["toolConfig"] = {"tools": tools}
                if tool_choice:
                    kwargs["toolConfig"]["toolChoice"] = {"tool": {"name": tool_choice}}
            resp = client.converse(**kwargs)
            usage = resp.get("usage", {})
            call_usage.update(usage)
            self._track_usage(usage)
            return resp

        t0 = time.perf_counter()
        try:
            try:
                return retry_with_backoff(_call)
            except Exception as e:
                err = str(e).lower()
                if _cache_refused(err):
                    self._stop_caching()
                    system[:] = _without_cache_points(system)
                    tools[:] = _without_cache_points(tools)
                    return retry_with_backoff(_call)
                raise
        finally:
            self._record_trace(purpose, call_usage, t0)

    def get_token_usage(self) -> Dict[str, Any]:
        """Return token counts and calculated cost for this adapter instance."""
        rates = bedrock_price_for_model(self.model_id)
        cost = (
            (self._input_tokens / 1_000_000) * rates["input"]
            + (self._cache_write_tokens / 1_000_000) * rates["input"] * 1.25
            + (self._cache_read_tokens / 1_000_000) * rates["input"] * 0.10
            + (self._output_tokens / 1_000_000) * rates["output"]
        )
        result: Dict[str, Any] = {
            "input_tokens": self._input_tokens,
            "output_tokens": self._output_tokens,
            "llm_calls": self._calls,
            "cost_usd": round(cost, 6),
            "context_tokens": getattr(self, "_largest_context", 0),
        }
        if self._cache_read_tokens > 0 or self._cache_write_tokens > 0:
            result["cache_read_tokens"] = self._cache_read_tokens
            result["cache_write_tokens"] = self._cache_write_tokens
            all_input = (
                self._input_tokens + self._cache_read_tokens + self._cache_write_tokens
            )
            uncached_cost = (
                (all_input / 1_000_000) * rates["input"]
                + (self._output_tokens / 1_000_000) * rates["output"]
            )
            result["cache_savings_usd"] = round(uncached_cost - cost, 6)
        return result


# ── Module-level helpers used by the agents/ SQL pipeline ────────────────────
# These share the same boto3 singleton / backoff / extract helpers above so
# agents no longer need a second Bedrock client implementation.

MODEL_ID = settings.bedrock_model_id
MODEL_ID_FAST = settings.bedrock_model_id_fast

_tl = threading.local()


def reset_token_usage() -> None:
    """Reset per-request token counters (call at the start of every agent run)."""
    _tl.total_input = 0
    _tl.total_output = 0
    _tl.calls = 0
    _tl.model_tokens = {}


def add_token_usage(input_tokens: int, output_tokens: int, model_id: str = "") -> None:
    _tl.total_input = getattr(_tl, "total_input", 0) + input_tokens
    _tl.total_output = getattr(_tl, "total_output", 0) + output_tokens
    _tl.calls = getattr(_tl, "calls", 0) + 1
    if model_id:
        if not hasattr(_tl, "model_tokens"):
            _tl.model_tokens = {}
        bucket = _tl.model_tokens.setdefault(model_id, {"input": 0, "output": 0})
        bucket["input"] += input_tokens
        bucket["output"] += output_tokens


def _compute_request_cost_usd() -> float:
    model_tokens: Dict[str, Dict[str, int]] = getattr(_tl, "model_tokens", {}) or {}
    if model_tokens:
        total = 0.0
        for mid, counts in model_tokens.items():
            rates = bedrock_price_for_model(mid)
            total += (counts["input"] / 1_000_000) * rates["input"]
            total += (counts["output"] / 1_000_000) * rates["output"]
        return round(total, 6)
    rates = bedrock_price_for_model(MODEL_ID)
    inp = getattr(_tl, "total_input", 0)
    out = getattr(_tl, "total_output", 0)
    return round((inp / 1_000_000) * rates["input"] + (out / 1_000_000) * rates["output"], 6)


def get_request_token_usage() -> Dict[str, Any]:
    """Aggregate token usage for the current agent request (thread-local)."""
    return {
        "input_tokens": getattr(_tl, "total_input", 0),
        "output_tokens": getattr(_tl, "total_output", 0),
        "llm_calls": getattr(_tl, "calls", 0),
        "cost_usd": _compute_request_cost_usd(),
    }


# Back-compat alias used by agents/api_agent.py
get_token_usage = get_request_token_usage


def _meter(model_id: str, label: str, purpose: str, usage: Dict[str, Any]) -> None:
    """Add one model call to the usage ledger (who pays is the caller's scope). Never raises."""
    try:
        from gemini_brain.usage import ledger
        ledger.add_call(model_id, label, purpose, usage)
    except Exception as e:  # noqa: BLE001
        logger.warning("usage ledger: call not metered for %s: %s", model_id, e)


def _record_module_trace(model_id: str, purpose: str, usage: Dict[str, Any], t0: float) -> None:
    """Same best-effort LLM trace write as BedrockAdapter._record_trace, for the
    module-level agents/ helpers below (no adapter instance to hang it off)."""
    _meter(model_id, model_id, purpose, usage)
    try:
        from gemini_brain.observability.llm_tracer import record_llm_trace
        record_llm_trace(
            model_id=model_id,
            label=model_id,
            purpose=purpose,
            input_tokens=usage.get("inputTokens", 0),
            output_tokens=usage.get("outputTokens", 0),
            duration_ms=(time.perf_counter() - t0) * 1000,
        )
    except Exception as e:
        logger.warning("LLM trace recording failed for %s: %s", model_id, e)


def converse(
    system_prompt: str,
    messages: List[Dict[str, Any]],
    temperature: float = 0.0,
    max_tokens: int = settings.bedrock_max_tokens,
    model_id: Optional[str] = None,
    purpose: str = "sql_agent",
) -> str:
    """Simple text-in / text-out Converse call used by leaf agents."""
    _model = model_id or MODEL_ID
    call_usage: Dict[str, Any] = {}
    system_prompt, messages = _inspect_outbound(_model, _model, purpose, system_prompt, messages)

    def _call():
        client = _client_for(_model)
        kwargs: Dict[str, Any] = dict(
            modelId=_model,
            system=[{"text": system_prompt}],
            messages=messages,
            inferenceConfig=_inference_config(_model, max_tokens, temperature),
        )
        if any(_model.startswith(p) for p in CROSS_REGION_PREFIXES):
            kwargs["toolConfig"] = PASS_THROUGH_TOOL_CONFIG
        resp = client.converse(**kwargs)
        usage = resp.get("usage", {})
        call_usage.update(usage)
        add_token_usage(usage.get("inputTokens", 0), usage.get("outputTokens", 0), model_id=_model)
        content = resp.get("output", {}).get("message", {}).get("content", [])
        return "\n".join(b["text"] for b in content if "text" in b)

    t0 = time.perf_counter()
    try:
        return retry_with_backoff(_call)
    finally:
        _record_module_trace(_model, purpose, call_usage, t0)


def converse_tools(
    system_prompt: str,
    messages: List[Dict[str, Any]],
    tools: List[Dict[str, Any]],
    temperature: float = 0.0,
    max_tokens: int = settings.bedrock_max_tokens,
    model_id: Optional[str] = None,
    purpose: str = "sql_agent",
    tool_choice: Optional[str] = None,
) -> Dict[str, Any]:
    """Module-level tool-calling Converse (agents / coordinator)."""
    _model = model_id or MODEL_ID
    call_usage: Dict[str, Any] = {}
    system_prompt, messages = _inspect_outbound(_model, _model, purpose, system_prompt, messages)

    def _call():
        client = _client_for(_model)
        kwargs: Dict[str, Any] = dict(
            modelId=_model,
            system=[{"text": system_prompt}],
            messages=messages,
            inferenceConfig=_inference_config(_model, max_tokens, temperature),
        )
        if tools:
            kwargs["toolConfig"] = {"tools": tools}
            if tool_choice:
                kwargs["toolConfig"]["toolChoice"] = {"tool": {"name": tool_choice}}
        resp = client.converse(**kwargs)
        usage = resp.get("usage", {})
        call_usage.update(usage)
        add_token_usage(usage.get("inputTokens", 0), usage.get("outputTokens", 0), model_id=_model)
        return resp

    t0 = time.perf_counter()
    try:
        return retry_with_backoff(_call)
    finally:
        _record_module_trace(_model, purpose, call_usage, t0)


# Alias matching the old agents.bedrock_client.converse_with_tools name
converse_with_tools = converse_tools
