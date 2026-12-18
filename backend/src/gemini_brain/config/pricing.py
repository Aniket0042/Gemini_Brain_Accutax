"""
pricing.py — Token pricing tables and cost calculators.

Extracted from:
  - gemini_brain_adapter.py  lines 511-519  (Gemini Brain _cost formula)
  - bedrock_client.py        lines 77-99    (Bedrock per-model pricing table)

Both pricing systems are preserved exactly.  The Gemini Brain formula is the
one used by the orchestrator; the Bedrock pricing table is used internally by
the BedrockAdapter for its own cost reporting.
"""
from __future__ import annotations


# ─────────────────────────────────────────────────────────────
# Gemini pricing (hardcoded in original _cost() — $/M tokens)
# ─────────────────────────────────────────────────────────────
GEMINI_INPUT_PRICE: float = 0.15   # $ per million input tokens
GEMINI_OUTPUT_PRICE: float = 0.60  # $ per million output tokens


# ─────────────────────────────────────────────────────────────
# Bedrock per-model pricing ($/M tokens)
# Keys are model-ID substrings matched against the full model ID.
# ─────────────────────────────────────────────────────────────
BEDROCK_MODEL_PRICING: dict[str, dict[str, float]] = {
    # Anthropic list prices, checked 2026-10-07 (claude.com/pricing). Bedrock
    # regional (in./apac.) profiles can carry a small premium over these.
    "claude-haiku-4-5":  {"input": 1.00, "output":  5.00},
    "claude-sonnet-5":   {"input": 2.00, "output": 10.00},  # also matches claude-sonnet-5-5 (same price)
    "claude-3-5-sonnet": {"input": 3.00, "output": 15.00},
    "claude-3-7-sonnet": {"input": 3.00, "output": 15.00},
    "claude-3-haiku":    {"input": 0.25, "output":  1.25},
    "claude-3-5-haiku":  {"input": 0.80, "output":  4.00},
    "claude-3-sonnet":   {"input": 3.00, "output": 15.00},
    # AWS Bedrock pricing page, Asia Pacific (Mumbai), checked 2026-12-04.
    "gemma-3-27b":       {"input": 0.23, "output":  0.38},
    # US/global list price after the 30 Jul 2026 cut; India (in.) profile price not yet confirmed.
    "gpt-5.6-luna":      {"input": 0.20, "output":  1.20},
    # Gemini API paid tier, Dec 2026 (third-party listings; check ai.google.dev/pricing). Gemma 4 has no confirmed
    # paid price: Hydrogen's rate is used so usage limits do not treat it as free.
    "gemini-4-neon":     {"input": 3.00, "output": 15.00},
    "gemini-4-carbon":   {"input": 4.00, "output": 20.00},
    "gemini-4-hydrogen": {"input": 1.50, "output":  7.50},
    "gemma-4":           {"input": 1.50, "output":  7.50},
    # OpenRouter list price (openrouter.ai/api/v1/models), checked 2026-12-15.
    # DeepSeek V3.2: AWS pricing page snapshot for the Mumbai group of regions (2026-12-18). Kimi K3.1 and Qwen3 235B:
    # Bedrock price NOT confirmed, OpenRouter list price used as an estimate.
    "deepseek.v3":       {"input": 0.74, "output": 2.22},
    "kimi-k3.1":         {"input": 0.207, "output": 8.10},
    "qwen3-235b":        {"input": 0.09, "output": 0.55},
    # Bedrock's own price for Super is not confirmed; this is OpenRouter's list price for the same model.
    "nemotron-super-3":  {"input": 0.075, "output": 0.40},
    "nemotron-3-ultra-550b-a55b:free": {"input": 0.0, "output": 0.0},   # before the paid entry: first match wins
    "nemotron-3-ultra":  {"input": 0.30, "output":  1.20},
    "_default":          {"input": 3.00, "output": 15.00},
}


def bedrock_price_for_model(model_id: str) -> dict[str, float]:
    """Return the $/M-token rates for a Bedrock model ID string.

    Iterates the pricing table looking for a substring match; falls back to
    the ``_default`` entry (Sonnet-tier pricing).

    Preserved exactly from ``bedrock_client._price_for_model``.
    """
    mid = model_id.lower()
    for key, rates in BEDROCK_MODEL_PRICING.items():
        if key != "_default" and key in mid:
            return rates
    return BEDROCK_MODEL_PRICING["_default"]


def gemini_brain_cost(
    gemini_input: int,
    gemini_output: int,
    bedrock_input: int,
    bedrock_output: int,
    bedrock_model_id: str,
) -> float:
    """Calculate total USD cost for a single Gemini Brain run.

    This is the *exact* cost formula of the old answer path (now removed).
    The Gemini portion uses fixed Flash pricing; the Bedrock portion branches on model-ID substring.

    Parameters
    ----------
    gemini_input : int
        Total Gemini input tokens across all calls in this run.
    gemini_output : int
        Total Gemini output tokens.
    bedrock_input : int
        Total Bedrock input tokens.
    bedrock_output : int
        Total Bedrock output tokens.
    bedrock_model_id : str
        The Bedrock model ID used for the reasoning step (determines pricing tier).
    """
    # Gemini cost (Flash pricing)
    gc = (gemini_input / 1e6) * GEMINI_INPUT_PRICE + (gemini_output / 1e6) * GEMINI_OUTPUT_PRICE

    # Bedrock cost from the same table as everything else, so a model change
    # cannot leave the cost shown on an answer at another model's rates.
    rates = bedrock_price_for_model(bedrock_model_id)
    bc = (bedrock_input / 1e6) * rates["input"] + (bedrock_output / 1e6) * rates["output"]

    return round(gc + bc, 6)
