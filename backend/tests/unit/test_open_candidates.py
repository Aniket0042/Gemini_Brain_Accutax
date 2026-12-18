"""Open-weight test candidates on Bedrock Mumbai (DeepSeek V3.2, Kimi K3.1, Qwen3 235B): picker entries are off by
default, use the default region and no cache points, and carry labels and prices."""
import pytest

from gemini_brain.agent import models
from gemini_brain.config.constants import DEEPSEEK_V32_ID, KIMI_K31_ID, QWEN3_235B_ID, model_label
from gemini_brain.config.pricing import bedrock_price_for_model
from gemini_brain.config.settings import settings
from gemini_brain.reasoning import bedrock_client as bc

CASES = [("deepseek-v3.2", DEEPSEEK_V32_ID, "DeepSeek V3.2", 0.74),
         ("kimi-k3.1", KIMI_K31_ID, "Kimi K3.1", 0.207),
         ("qwen3-235b", QWEN3_235B_ID, "Qwen3 235B", 0.09)]


@pytest.mark.parametrize("key,model_id,label,price_in", CASES)
def test_entry(key, model_id, label, price_in, monkeypatch):
    m = models.get(key)
    pub = m.to_public()
    assert m.bedrock_id() == model_id and not models.caches(model_id)
    assert pub["provider"] == "bedrock" and pub["label"] == label and pub["latency_class"] != "slow"
    assert model_label(model_id) == label
    assert bedrock_price_for_model(model_id)["input"] == price_in
    assert bc.region_for(model_id) == ""          # called in the default region (Mumbai)
    monkeypatch.setattr(settings, "agent_models", "sonnet-5,haiku-4.5")
    assert key not in [x.key for x in models.enabled()]
    monkeypatch.setattr(settings, "agent_models", f"sonnet-5,{key}")
    assert [x.key for x in models.enabled()] == ["sonnet-5", key]
