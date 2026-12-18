"""
models.py — The Claude models a user can pick to answer (plan docs/CONTEXT_MODELS_REPORTS_PLAN.md, phase 2).

The same agent answers with every model: same tools, data, rules and thread history. The picked model
only plans the tool calls and writes the answer. UAE VAT law answers keep their own model (vat_kb).

The browser sends a key ("sonnet-5"), never a Bedrock model id. Which keys are offered is a deployment
setting (AGENT_MODELS), so a model is switched on only after it passes the real and golden question sets.
Models other than the default can be limited to a list of users (AGENT_MODEL_USERS) until usage limits
exist. An unknown, switched-off or not-allowed key answers with the default.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Sequence

from gemini_brain.config.constants import (
    GEMINI4_CARBON_ID, GEMINI4_HYDROGEN_ID, GEMINI4_NEON_ID, GEMMA3_27B_ID, GEMMA4_26B_ID, GEMMA4_31B_ID, HAIKU3_ID,
    DEEPSEEK_V32_ID, HAIKU45_ID, KIMI_K31_ID, LUNA_ID, NEMOTRON3_SUPER_ID, NEMOTRON3_ULTRA_ID, QWEN3_235B_ID,
    SONNET5_ID,
)
from gemini_brain.config.pricing import bedrock_price_for_model
from gemini_brain.config.settings import settings

AUTO = "auto"


@dataclass(frozen=True)
class AgentModel:
    key: str
    label: str
    tier: str
    description: str
    model_id: str
    #: Bedrock prompt caching (cache points on the system prompt and tools). Claude 3 Haiku refuses it.
    cache: bool = True
    #: Write-only models: the key of the model that runs the tools and writes the fallback answer. This model then
    #: rewrites the answer from that conversation with no tools (agent/final_writer.py). Empty: this model does both.
    planner_key: str = ""

    def planner(self) -> Optional["AgentModel"]:
        """The model that runs the tools for a write-only model, else None."""
        return _BY_KEY.get(self.planner_key) if self.planner_key else None

    def bedrock_id(self) -> str:
        """The default model follows AGENT_MODEL_ID when it is set, as before the picker."""
        if self.key == DEFAULT_KEY and settings.agent_model_id:
            return settings.agent_model_id
        setting = _OVERRIDES.get(self.key)
        return (getattr(settings, setting) if setting else "") or self.model_id

    def to_public(self) -> Dict[str, Any]:
        """The model in the shape of api.models.ModelInfo."""
        rates = bedrock_price_for_model(self.bedrock_id())
        # Free OpenRouter variants run on a shared queue: 30-90 s an answer, sometimes up to the 2-minute limit.
        slow = self.bedrock_id().endswith(":free")
        return {
            "key": self.key,
            "label": self.label,
            "description": f"{self.tier}. {self.description}",
            "provider": ("google" if self.bedrock_id().startswith(_GOOGLE_PREFIX)
                         else "openrouter" if self.bedrock_id().startswith(_OPENROUTER_PREFIX) else "bedrock"),
            "supports": ["tools"],
            "efforts": [],
            "cost_per_mtok": {"input": rates["input"], "output": rates["output"]},
            "latency_class": "slow" if slow else "standard" if self.key == DEFAULT_KEY else "fast",
            "latency_note": "Slow: answers can take 1-2 minutes." if slow else "",
            "primary": True,
            "available": True,
        }


MODELS: Sequence[AgentModel] = (
    AgentModel("sonnet-5", "Claude Sonnet 5", "Balanced",
               "Most accurate; the default for analysis, comparisons and reports.", SONNET5_ID),
    AgentModel("haiku-4.5", "Claude Haiku 4.5", "Fast",
               "Quicker and about half the cost; best for lookups and lists.", HAIKU45_ID),
    AgentModel("haiku-3", "Claude Haiku 3", "Cheapest",
               "Lowest cost; simple single-figure lookups.", HAIKU3_ID, cache=False),
    # Not Claude: Bedrock prompt caching is Claude/Nova only, so no cache points.
    AgentModel("gemma-3", "Gemma 3 27B", "Open model",
               "Google's open model; low cost, for trying out against the Claude models.", GEMMA3_27B_ID,
               cache=False),
    # Not Claude. Cache points stay off until a VM call shows Converse accepts them for OpenAI models.
    AgentModel("luna", "GPT-5.6 Luna", "Cheapest",
               "OpenAI's low-cost model; about a fifth of Haiku 4.5's price, for lookups and lists.", LUNA_ID,
               cache=False),
    # Google's Gemini API, not Bedrock (ids "gemini-api/...": reasoning/openai_compat_client.py). These models get
    # extra Gemini-only instructions after the shared system prompt (agent/prompt_gemini.py); Claude's never change.
    # Gemma 4 writes only: Claude Sonnet 5 pulls the figures (Gemma's tool use and its Gemini API quota are too weak for
    # the tool loop), then Gemma writes the answer from them. Sonnet's own answer is shown if Gemma fails.
    AgentModel("gemma-4", "Gemma 4 26B", "Open model",
               "Google's open model writes the answer; Claude Sonnet 5 fetches the figures.", GEMMA4_26B_ID,
               cache=False, planner_key="sonnet-5"),
    AgentModel("gemma-4-31b", "Gemma 4 31B", "Open model",
               "Google's largest open model writes the answer; Claude Sonnet 5 fetches the figures. Slower.",
               GEMMA4_31B_ID, cache=False, planner_key="sonnet-5"),
    AgentModel("gemini-4-neon", "Gemini 4 Neon", "Balanced",
               "Google's balanced model; strong at multi-step tool use.", GEMINI4_NEON_ID, cache=False),
    AgentModel("gemini-4-carbon", "Gemini 4 Carbon", "Most capable",
               "Google's top model; about twice Sonnet 5's price.", GEMINI4_CARBON_ID, cache=False),
    AgentModel("gemini-4-hydrogen", "Gemini 4 Hydrogen", "Fast",
               "Google's fast, low-cost model; for lookups and lists.", GEMINI4_HYDROGEN_ID, cache=False),
    # OpenRouter, not Bedrock (ids "openrouter/...": reasoning/openai_compat_client.py). Open-weight reasoning model.
    AgentModel("nemotron-3-ultra", "Nemotron 3 Ultra", "Open model",
               "NVIDIA's largest open model; low cost, for trying out against the Claude models.", NEMOTRON3_ULTRA_ID,
               cache=False),
    # Bedrock, but in BEDROCK_NEMOTRON_REGION (Frankfurt): Mumbai lists it and hangs. A smaller model than Ultra.
    AgentModel("nemotron-3-super", "Nemotron 3 Super", "Open model",
               "NVIDIA's mid-size open model on AWS; fast and low cost, a smaller model than Ultra.",
               NEMOTRON3_SUPER_ID, cache=False),
    # Open-weight models on Bedrock Mumbai, added for testing (off until listed in AGENT_MODELS).
    AgentModel("deepseek-v3.2", "DeepSeek V3.2", "Open model",
               "DeepSeek's open model on AWS Mumbai; for trying out against the Claude models.", DEEPSEEK_V32_ID,
               cache=False),
    AgentModel("kimi-k3.1", "Kimi K3.1", "Open model",
               "Moonshot's open model on AWS (India profile); for trying out against the Claude models.", KIMI_K31_ID,
               cache=False),
    AgentModel("qwen3-235b", "Qwen3 235B", "Open model",
               "Alibaba's open model on AWS Mumbai; for trying out against the Claude models.", QWEN3_235B_ID,
               cache=False),
)
DEFAULT_KEY = "sonnet-5"
_GOOGLE_PREFIX = "gemini-api/"
_OPENROUTER_PREFIX = "openrouter/"
#: Picker keys whose Bedrock id a setting can replace (a newer version or another region's profile).
_OVERRIDES = {"gemma-3": "agent_gemma_model_id", "luna": "agent_luna_model_id",
              "nemotron-3-ultra": "agent_nemotron_model_id"}
_BY_KEY = {m.key: m for m in MODELS}


def default() -> AgentModel:
    return _BY_KEY[DEFAULT_KEY]


def get(key: Optional[str]) -> Optional[AgentModel]:
    return _BY_KEY.get(str(key or "").strip().lower())


def enabled() -> List[AgentModel]:
    """The models this deployment offers (AGENT_MODELS), default first."""
    keys = [k.strip().lower() for k in (settings.agent_models or "").split(",") if k.strip()]
    out = [default()] + [m for m in MODELS if m.key in keys and m.key != DEFAULT_KEY]
    return out


def allowed(user_id: Any = None, email: Optional[str] = None) -> List[AgentModel]:
    """The models this user may pick: the default always; the others when AGENT_MODEL_USERS is empty or
    lists the user's email (any case) or id."""
    people = {p.strip().lower() for p in (settings.agent_model_users or "").split(",") if p.strip()}
    if people and str(user_id).lower() not in people and (email or "").strip().lower() not in people:
        return [default()]
    return enabled()


def resolve(requested: Optional[str], allowed_keys: Sequence[str], saved: Optional[str] = None) -> AgentModel:
    """The model that answers: the requested key if allowed; for "auto" or none, the thread's saved key if
    still allowed; otherwise the default."""
    allowed_set = set(allowed_keys or [DEFAULT_KEY])
    key = str(requested or "").strip().lower()
    if key in ("", AUTO):
        key = str(saved or "").strip().lower()
    model = get(key)
    return model if model and model.key in allowed_set else default()


def caches(model_id: str) -> bool:
    """Whether the agent marks prompts for caching with this Bedrock model."""
    for m in MODELS:
        if model_id in (m.model_id, m.bedrock_id()):
            return m.cache
    lowered = (model_id or "").lower()
    return not any(name in lowered for name in ("claude-3-haiku", "gemma", "openai", "gemini", "openrouter/", "nvidia."))
