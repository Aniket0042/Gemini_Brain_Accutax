"""NVIDIA models on Bedrock (Nemotron 3 Super) are called in BEDROCK_NEMOTRON_REGION; every other model keeps the
default client. No network: fake clients record which region served the call."""
import pytest

from gemini_brain.agent import models
from gemini_brain.config.constants import HAIKU45_ID, NEMOTRON3_SUPER_ID, SONNET5_ID, model_label
from gemini_brain.config.pricing import bedrock_price_for_model
from gemini_brain.config.settings import settings
from gemini_brain.reasoning import bedrock_client as bc

USER = [{"role": "user", "content": [{"text": "Revenue?"}]}]
REPLY = {"output": {"message": {"role": "assistant", "content": [{"text": "AED 5."}]}},
         "stopReason": "end_turn", "usage": {"inputTokens": 10, "outputTokens": 3, "totalTokens": 13}}


class FakeClient:
    def __init__(self, region):
        self.region = region
        self.calls = []

    def converse(self, **kwargs):
        self.calls.append(kwargs)
        return REPLY


@pytest.fixture(autouse=True)
def _regions(monkeypatch):
    monkeypatch.setattr(settings, "bedrock_region", "ap-south-1")
    monkeypatch.setattr(settings, "bedrock_nemotron_region", "eu-central-1")
    made = {}
    monkeypatch.setattr(bc, "_regional_clients", {})
    monkeypatch.setattr(bc, "_bedrock_client", None)

    def fake_boto_client(service, region_name=None, config=None):
        made.setdefault(region_name, FakeClient(region_name))
        return made[region_name]

    monkeypatch.setattr(bc.boto3, "client", fake_boto_client)
    return made


def test_only_nvidia_ids_leave_the_default_region():
    assert bc.region_for(NEMOTRON3_SUPER_ID) == "eu-central-1"
    for mid in (SONNET5_ID, HAIKU45_ID, "in.openai.gpt-5.6-luna", "google.gemma-3-27b-it", "", None):
        assert bc.region_for(mid) == ""


def test_setting_the_default_region_for_nvidia_keeps_one_client(monkeypatch):
    monkeypatch.setattr(settings, "bedrock_nemotron_region", "ap-south-1")   # Mumbai fixed: no special case left
    assert bc.region_for(NEMOTRON3_SUPER_ID) == ""


def test_super_is_called_in_frankfurt_and_claude_in_mumbai(_regions):
    bc.BedrockAdapter(NEMOTRON3_SUPER_ID).converse("sys", USER)
    bc.BedrockAdapter(NEMOTRON3_SUPER_ID).converse_with_tools("sys", USER, [])
    bc.BedrockAdapter(SONNET5_ID).converse("sys", USER)
    assert len(_regions["eu-central-1"].calls) == 2 and _regions["eu-central-1"].calls[0]["modelId"] == NEMOTRON3_SUPER_ID
    assert len(_regions["ap-south-1"].calls) == 1 and _regions["ap-south-1"].calls[0]["modelId"] == SONNET5_ID


def test_module_level_calls_use_the_same_region(_regions):
    bc.converse_tools("sys", USER, [], model_id=NEMOTRON3_SUPER_ID)
    assert len(_regions["eu-central-1"].calls) == 1 and "ap-south-1" not in _regions


def test_regional_client_is_made_once(_regions):
    assert bc.get_bedrock_client("eu-central-1") is bc.get_bedrock_client("eu-central-1")
    assert bc.get_bedrock_client("eu-central-1") is not bc.get_bedrock_client()


def test_picker_entry(monkeypatch):
    m = models.get("nemotron-3-super")
    pub = m.to_public()
    assert m.bedrock_id() == NEMOTRON3_SUPER_ID and not models.caches(m.bedrock_id())
    assert pub["provider"] == "bedrock" and pub["label"] == "Nemotron 3 Super"
    assert model_label(NEMOTRON3_SUPER_ID) == "Nemotron 3 Super"
    assert bedrock_price_for_model(NEMOTRON3_SUPER_ID)["input"] == 0.075
    monkeypatch.setattr(settings, "agent_models", "sonnet-5,haiku-4.5")
    assert "nemotron-3-super" not in [x.key for x in models.enabled()]
    monkeypatch.setattr(settings, "agent_models", "sonnet-5,nemotron-3-super")
    assert [x.key for x in models.enabled()] == ["sonnet-5", "nemotron-3-super"]
