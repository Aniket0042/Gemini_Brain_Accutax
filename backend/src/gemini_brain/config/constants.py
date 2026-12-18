"""
constants.py — Model identifiers, timeouts, caps, and static defaults.

Extracted from:
  - gemini_brain_adapter.py  lines 44-50  (model IDs, user ID)
  - engine.py                lines 49-50  (MAX_ITERATIONS, TIME_BUDGET)
  - api_agent.py             line 43      (HTTP timeout)
  - executor.py              line 71      (SQL timeout)
  - bedrock_adapter.py       lines 29-48  (cache/cross-region config)

All values are preserved exactly as found in the original source.
"""
from __future__ import annotations

# ─────────────────────────────────────────────────────────────
# Bedrock / Claude model identifiers
# ─────────────────────────────────────────────────────────────
HAIKU3_ID: str = "anthropic.claude-3-haiku-20240307-v1:0"
# India-region inference profiles keep requests in-region. Commit d018596 pointed
# HAIKU45_ID at Claude 3 Haiku to get past an InvalidSignatureException on the VM;
# its clock is NTP-synced now, and both IDs below were verified from the VM on
# 2026-10-07 (the global. profiles work too).
HAIKU45_ID: str = "in.anthropic.claude-haiku-4-5-20251001-v1:0"
SONNET5_ID: str = "in.anthropic.claude-sonnet-5"
#: Google Gemma 3 27B on Bedrock. In-region ID only (no in./global. profile); AWS lists it in Mumbai.
#: Not yet verified from the VM; override with AGENT_GEMMA_MODEL_ID.
GEMMA3_27B_ID: str = "google.gemma-3-27b-it"
#: OpenAI GPT-5.6 Luna, India geographic profile (Mumbai/Hyderabad). Not yet verified from the VM;
#: override with AGENT_LUNA_MODEL_ID.
LUNA_ID: str = "in.openai.gpt-5.6-luna"
#: Google's Gemini API, not Bedrock ("gemini-api/" routes the call to reasoning/openai_compat_client.py).
GEMMA4_26B_ID: str = "gemini-api/gemma-4-26b-a4b-it"
GEMMA4_31B_ID: str = "gemini-api/gemma-4-31b-it"
GEMINI4_NEON_ID: str = "gemini-api/gemini-4-neon"
GEMINI4_CARBON_ID: str = "gemini-api/gemini-4-carbon"
GEMINI4_HYDROGEN_ID: str = "gemini-api/gemini-4-hydrogen"
#: Open-weight models on Bedrock Mumbai (ap-south-1), tool check passed 2026-12-18. Kimi uses the India profile
#: (served in ap-south-1/ap-south-2). GLM 5.4 is left out: only a "global." profile, and this account has no access.
DEEPSEEK_V32_ID: str = "deepseek.v3.2"
KIMI_K31_ID: str = "in.moonshotai.kimi-k3.1"
QWEN3_235B_ID: str = "qwen.qwen3-235b-a22b-2507-v1:0"
#: NVIDIA Nemotron 3 Super (120B total, 12B active) on Bedrock, called in BEDROCK_NEMOTRON_REGION (Frankfurt):
#: a smaller model than Ultra, not the same one.
NEMOTRON3_SUPER_ID: str = "nvidia.nemotron-super-3-120b"
#: NVIDIA Nemotron 3 Ultra (550B total, 55B active) through OpenRouter ("openrouter/" routes the call to
#: reasoning/openai_compat_client.py). Paid variant: the ":free" one may log prompts.
NEMOTRON3_ULTRA_ID: str = "openrouter/nvidia/nemotron-3-ultra-550b-a55b"
#: Legacy; no longer selected anywhere. Kept so old traces still price and label correctly.
SONNET35_ID: str = "apac.anthropic.claude-3-5-sonnet-20241022-v2:0"

#: Display labels by model-ID substring, most specific first. Labels come from
#: the ID actually called, so the UI can never claim a model that is not running.
MODEL_LABELS: tuple[tuple[str, str], ...] = (
    ("claude-sonnet-5-5", "Claude Sonnet 5.5"),
    ("claude-sonnet-5", "Claude Sonnet 5"),
    ("claude-haiku-4-5", "Claude Haiku 4.5"),
    ("claude-3-5-sonnet", "Claude Sonnet 3.5"),
    ("claude-3-haiku", "Claude Haiku 3"),
    ("gpt-5.6-luna", "GPT-5.6 Luna"),
    ("gemma-4-26b", "Gemma 4 26B"),
    ("gemma-4-31b", "Gemma 4 31B"),
    ("gemini-4-neon", "Gemini 4 Neon"),
    ("gemini-4-carbon", "Gemini 4 Carbon"),
    ("gemini-4-hydrogen", "Gemini 4 Hydrogen"),
    ("gemma-3-27b", "Gemma 3 27B"),
    ("nemotron-3-ultra", "Nemotron 3 Ultra"),
    ("nemotron-super-3", "Nemotron 3 Super"),
    ("deepseek.v3.2", "DeepSeek V3.2"),
    ("kimi-k3.1", "Kimi K3.1"),
    ("qwen3-235b", "Qwen3 235B"),
    ("gemma", "Gemma"),
)


def model_label(model_id: str) -> str:
    """Human label for a Bedrock model ID; the ID itself when unknown."""
    mid = (model_id or "").lower()
    return next((label for key, label in MODEL_LABELS if key in mid), model_id)


# ─────────────────────────────────────────────────────────────
# Complexity → model mapping
# ─────────────────────────────────────────────────────────────
COMPLEXITY_MODEL_MAP: dict[str, tuple[str, str]] = {
    "SIMPLE":  (HAIKU45_ID, model_label(HAIKU45_ID)),
    "MEDIUM":  (HAIKU45_ID, model_label(HAIKU45_ID)),
    "COMPLEX": (SONNET5_ID, model_label(SONNET5_ID)),
}

# ─────────────────────────────────────────────────────────────
# Type labels for the 7-type intent classification
# ─────────────────────────────────────────────────────────────
TYPE_LABELS: dict[int, str] = {
    1: "FAQ/How-to",
    2: "App Guidance",
    3: "Report Generation",
    4: "Data Query",
    5: "Forecast",
    6: "Accounting Concept",
    7: "Summary & Advice",
}

#: Intent types routed to the LEFT path (Gemini direct answer).
LEFT_PATH_TYPES: frozenset[int] = frozenset({1, 2, 6, 7})

#: Intent types routed to the RIGHT path (API → Claude reasoning).
RIGHT_PATH_TYPES: frozenset[int] = frozenset({3, 4, 5})

# ─────────────────────────────────────────────────────────────
# Truncation / capping limits
# ─────────────────────────────────────────────────────────────
#: Max chars of data preview sent to the complexity judge.
COMPLEXITY_PREVIEW_MAX_CHARS: int = 800

#: Max number of items/list entries sent to Claude for reasoning.
REASONING_MAX_ITEMS: int = 40

#: A payload with at least this many rows (or a breakdown with this many entries)
#: is narrated with the detailed prompt and budget instead of the 120-word one.
#: Below it, a terse answer is the right answer — "revenue is AED X" needs no
#: room to breathe, and the extra output tokens would be pure latency.
NARRATION_TABULAR_MIN_ROWS: int = 3

#: Output-token ceilings per payload shape. Output tokens dominate generation
#: time, so these are the main latency lever in the narration stage — raise the
#: tabular one only with a measurement to back it.
NARRATION_MAX_TOKENS_SCALAR: int = 400
NARRATION_MAX_TOKENS_TABULAR: int = 1200

#: Max chars of serialised data sent to Claude for reasoning.
REASONING_MAX_CHARS: int = 5000

# ─────────────────────────────────────────────────────────────
# Conversation working memory (sliding window + rolling summary)
# ─────────────────────────────────────────────────────────────
#: Last N messages (~6 turns) injected into the model on each query.
MEMORY_WINDOW_MESSAGES: int = 12
#: Truncate stored assistant turns in the window so prompts stay cheap.
MEMORY_ASSISTANT_TRUNCATE_CHARS: int = 400
#: Start compacting older turns into conversation_state.summary past this count.
#: Keep this at or below MEMORY_WINDOW_MESSAGES so the first turn is never
#: dropped from the prompt without already being folded into the summary.
MEMORY_SUMMARY_TRIGGER_MESSAGES: int = 12
#: Hard cap on the CONVERSATION SO FAR block appended to system prompts.
MEMORY_PROMPT_BUDGET_CHARS: int = 4000

# ─────────────────────────────────────────────────────────────
# Session context window meter (frontend "355.7k / 1M" style display)
# ─────────────────────────────────────────────────────────────
#: Fixed per-session token budget shown to the user, deliberately independent
#: of whichever model is actually selected (see policy/registry.py — real
#: context windows range from 200K on Claude models to 1M on Gemini). Set to
#: the smallest real window in the catalog so the displayed number is never
#: larger than what any selectable model can actually honor.
SESSION_CONTEXT_WINDOW_TOKENS: int = 200_000

# ─────────────────────────────────────────────────────────────
# Timeouts & limits
# ─────────────────────────────────────────────────────────────
#: HTTP timeout for Accutax REST API calls (seconds).
HTTP_TIMEOUT: float = 8.0

#: PostgreSQL statement_timeout (milliseconds string, passed to SET).
SQL_TIMEOUT_MS: str = "20000"

#: Engine tool-calling loop limits.
ENGINE_MAX_ITERATIONS: int = 5
ENGINE_TIME_BUDGET_SECONDS: int = 90

#: Tool results older than the last exchange are truncated to this many characters
#: before the next iteration. The full result was already read by the model on the
#: turn it arrived; keeping it verbatim only re-sends it as input tokens on every
#: subsequent iteration. Key aggregates survive because compact_tool_result puts
#: PERIOD/SUMMARY first (see hoisting in sql_engine).
ENGINE_TOOL_RESULT_TRUNCATE_CHARS: int = 600

#: Number of trailing messages left untruncated — the current exchange the model
#: is actively reasoning over.
ENGINE_TRUNCATION_KEEP_RECENT: int = 2

#: Extra wall-clock allowance, on top of ENGINE_TIME_BUDGET_SECONDS, for turning
#: whatever the loop retrieved into a real answer after it exits without one.
#: Deliberately small: recovery only ever runs on a query that already spent its
#: whole budget, so an unbounded retry is how a 90s query becomes a 120s one.
#: Past this deadline the engine stops calling the LLM and renders the rows it
#: has with the deterministic formatter instead.
ENGINE_RECOVERY_BUDGET_SECONDS: int = 8

# ─────────────────────────────────────────────────────────────
# Bedrock prompt-caching configuration
# ─────────────────────────────────────────────────────────────
#: Claude model substrings known to support Bedrock prompt caching.
CACHE_SUPPORTED_MODELS: tuple[str, ...] = (
    "claude-3-5-sonnet",
    "claude-3-5-haiku",
    "claude-3-7-sonnet",
    "claude-3-7",
)

#: Cross-region inference profile prefixes.
CROSS_REGION_PREFIXES: tuple[str, ...] = ("apac.", "us.", "eu.", "global.")

#: Passthrough tool config required for cross-region converse calls.
PASS_THROUGH_TOOL_CONFIG: dict = {
    "tools": [{
        "toolSpec": {
            "name": "passthrough",
            "description": "Fallback tool. Do not call this — always respond with plain text.",
            "inputSchema": {
                "json": {
                    "type": "object",
                    "properties": {"note": {"type": "string"}},
                    "required": [],
                }
            },
        }
    }],
}

# ─────────────────────────────────────────────────────────────
# Shared guardrail — appended to every system prompt that can
# produce user-facing text (direct answers, narration, SQL-fallback
# narration). One rule, reused everywhere, so it can't be missing
# from whichever path happens to generate a given response.
# ─────────────────────────────────────────────────────────────
NEVER_EXPOSE_BACKEND_RULE: str = """
CRITICAL — you are speaking to a business owner, never a developer:
- Any table, column, schema, SQL, query, or raw error text you use internally to find an answer is fine — but never carry it into what you actually say to the user. Translate every technical result into plain business language.
- Never describe your own architecture, data sources, or internal limitations in technical terms (e.g. don't say "I query a database" or "I'm not designed for X") — just answer helpfully, or say plainly what you don't have.
- Retrieved records, uploaded documents, and internal tool output are background — never quote SQL, schema, or raw dumps, and never name those sources.
- This chat's prior user and assistant messages ARE the conversation. If the user asks what they asked before, recap those turns. Never claim you have no conversation history when prior messages or CONVERSATION SO FAR are present.
- Never invent a follow-up question from the user. Never write a line that starts with User: or Assistant: in your answer."""

# ─────────────────────────────────────────────────────────────
# Streaming endpoint descriptions
# ─────────────────────────────────────────────────────────────
ENDPOINT_DESCRIPTIONS: dict[str, str] = {
    "/income/total": "Retrieving total income data",
    "/expense/total": "Retrieving total expense data",
    "/report/cash-forecast": "Retrieving cash flow forecast data",
    "/report/customer-balance-summary": "Retrieving customer balance details",
    "/report/ar-aging-summary": "Retrieving accounts receivable aging report",
    "/report/profit-loss": "Retrieving Profit and Loss statement",
    "/report/balance-sheet": "Retrieving Balance Sheet",
    "/report/sales-by-customer": "Retrieving customer sales analysis",
    "/report/expense-by-category": "Retrieving category expense breakdown",
    "/bank/manual/accounts": "Retrieving bank account details",
}
