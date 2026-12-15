"""NVIDIA Nemotron 3 Ultra through OpenRouter: routing by "openrouter/" id, the request body (key, reasoning hidden,
no-logging providers, output cap), usage counting, and the picker entry. No network: a fake API serves the replies."""
import json

import httpx
import pytest

from gemini_brain.agent import models
from gemini_brain.config.constants import GEMMA4_26B_ID, NEMOTRON3_ULTRA_ID, SONNET5_ID, model_label
from gemini_brain.config.pricing import bedrock_price_for_model
from gemini_brain.config.settings import settings
from gemini_brain.reasoning import openai_compat_client as oc


@pytest.fixture(autouse=True)
def _isolated(monkeypatch):
    monkeypatch.setattr(settings, "openrouter_api_key", "or-test-key")
    monkeypatch.setattr(settings, "gemini_api_key", "g-test-key")
    monkeypatch.setattr(settings, "openrouter_max_attempts", 3)
    monkeypatch.setattr(settings, "openrouter_output_cap", 8000)
    monkeypatch.setattr(settings, "openrouter_reasoning_effort", "")
    monkeypatch.setattr(settings, "openrouter_deny_data_collection", True)
    monkeypatch.setattr(oc.time, "sleep", lambda s: None)


def fake_api(monkeypatch, replies):
    sent = []
    queue = list(replies)

    def handler(request):
        sent.append({"url": str(request.url), "auth": request.headers.get("authorization"),
                     "body": json.loads(request.content)})
        status, payload = queue.pop(0)
        return httpx.Response(status, json=payload)

    real_client = httpx.Client
    monkeypatch.setattr(oc.httpx, "Client", lambda **kw: real_client(transport=httpx.MockTransport(handler)))
    return sent


def completion(content=None, tool_calls=None, usage=None):
    msg = {"role": "assistant", "content": content}
    if tool_calls:
        msg["tool_calls"] = tool_calls
    return {"choices": [{"message": msg, "finish_reason": "tool_calls" if tool_calls else "stop"}],
            "usage": usage or {"prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120}}


USER = [{"role": "user", "content": [{"text": "Revenue?"}]}]


def test_openrouter_ids_route_to_the_adapter():
    assert oc.is_openai_compat(NEMOTRON3_ULTRA_ID) and oc.is_openrouter(NEMOTRON3_ULTRA_ID)
    assert not oc.is_openrouter(GEMMA4_26B_ID) and not oc.is_openai_compat(SONNET5_ID)
    a = oc.make_adapter(NEMOTRON3_ULTRA_ID)
    assert isinstance(a, oc.OpenAICompatAdapter) and a.api_model == "nvidia/nemotron-3-ultra-550b-a55b"
    assert oc.make_adapter(GEMMA4_26B_ID).api_model == "gemma-4-26b-a4b-it"


def test_request_goes_to_openrouter_with_its_key_and_safe_options(monkeypatch):
    sent = fake_api(monkeypatch, [(200, completion("AED 5."))])
    out = oc.OpenAICompatAdapter(NEMOTRON3_ULTRA_ID).converse_with_tools(
        "SYS", USER, [{"toolSpec": {"name": "t", "inputSchema": {"json": {}}}}], max_tokens=3000)
    req = sent[0]
    assert req["url"] == "https://openrouter.ai/api/v1/chat/completions"
    assert req["auth"] == "Bearer or-test-key"
    body = req["body"]
    assert body["model"] == "nvidia/nemotron-3-ultra-550b-a55b"
    assert body["max_tokens"] == 8000
    assert body["reasoning"] == {"exclude": True}
    assert body["provider"] == {"data_collection": "deny"}
    assert "reasoning_effort" not in body
    assert body["messages"][0] == {"role": "system", "content": "SYS"}   # no Gemini lines
    assert out["output"]["message"]["content"] == [{"text": "AED 5."}]


def test_effort_setting_is_sent(monkeypatch):
    monkeypatch.setattr(settings, "openrouter_reasoning_effort", "low")
    sent = fake_api(monkeypatch, [(200, completion("ok"))])
    oc.OpenAICompatAdapter(NEMOTRON3_ULTRA_ID).converse("s", USER)
    assert sent[0]["body"]["reasoning"] == {"exclude": True, "effort": "low"}


def test_gemini_requests_are_unchanged(monkeypatch):
    sent = fake_api(monkeypatch, [(200, completion("ok"))])
    oc.OpenAICompatAdapter(GEMMA4_26B_ID).converse("s", USER)
    assert sent[0]["auth"] == "Bearer g-test-key"
    assert "provider" not in sent[0]["body"] and "reasoning" not in sent[0]["body"]
    assert "openrouter" not in sent[0]["url"]


def test_missing_key_fails_clearly(monkeypatch):
    monkeypatch.setattr(settings, "openrouter_api_key", "")
    with pytest.raises(oc.ProviderError, match="OPENROUTER_API_KEY"):
        oc.OpenAICompatAdapter(NEMOTRON3_ULTRA_ID).converse("s", USER)


def test_busy_error_inside_a_200_is_retried(monkeypatch):
    busy = {"error": {"code": 502, "message": "upstream down"}}
    sent = fake_api(monkeypatch, [(200, busy), (200, completion("ok"))])
    assert oc.OpenAICompatAdapter(NEMOTRON3_ULTRA_ID).converse("s", USER) == "ok"
    assert len(sent) == 2


def test_other_error_inside_a_200_is_raised(monkeypatch):
    fake_api(monkeypatch, [(200, {"error": {"code": 400, "message": "bad tool schema"}})])
    with pytest.raises(oc.ProviderError, match="bad tool schema"):
        oc.OpenAICompatAdapter(NEMOTRON3_ULTRA_ID).converse("s", USER)


def test_reasoning_tokens_are_not_counted_twice(monkeypatch):
    usage = {"prompt_tokens": 1000, "completion_tokens": 300, "total_tokens": 1300,
             "completion_tokens_details": {"reasoning_tokens": 250}}
    fake_api(monkeypatch, [(200, completion("ok", usage=usage))])
    a = oc.OpenAICompatAdapter(NEMOTRON3_ULTRA_ID)
    resp = a.converse_with_tools("s", USER, [])
    assert resp["usage"]["outputTokens"] == 300 and resp["usage"]["inputTokens"] == 1000
    # Gemini keeps its own rule: reasoning added on top.
    assert oc.converse_usage(usage)["outputTokens"] == 550


def test_tool_calls_come_back_as_converse(monkeypatch):
    call = {"id": "c1", "type": "function", "function": {"name": "get_sales", "arguments": '{"org": 24}'}}
    fake_api(monkeypatch, [(200, completion(None, [call]))])
    resp = oc.OpenAICompatAdapter(NEMOTRON3_ULTRA_ID).converse_with_tools(
        "s", USER, [{"toolSpec": {"name": "get_sales", "inputSchema": {"json": {}}}}])
    assert resp["stopReason"] == "tool_use"
    assert resp["output"]["message"]["content"] == [
        {"toolUse": {"toolUseId": "c1", "name": "get_sales", "input": {"org": 24}}}]


def test_picker_entry(monkeypatch):
    m = models.get("nemotron-3-ultra")
    assert m.bedrock_id() == NEMOTRON3_ULTRA_ID and not models.caches(m.bedrock_id())
    pub = m.to_public()
    assert pub["provider"] == "openrouter" and pub["label"] == "Nemotron 3 Ultra"
    assert pub["cost_per_mtok"] == {"input": 0.30, "output": 1.20}
    assert bedrock_price_for_model(NEMOTRON3_ULTRA_ID)["input"] == 0.30
    assert model_label(NEMOTRON3_ULTRA_ID) == "Nemotron 3 Ultra"
    monkeypatch.setattr(settings, "agent_nemotron_model_id", NEMOTRON3_ULTRA_ID + ":free")
    assert m.bedrock_id().endswith(":free") and m.to_public()["cost_per_mtok"] == {"input": 0.0, "output": 0.0}
    assert m.to_public()["latency_class"] == "slow" and "1-2 minutes" in m.to_public()["latency_note"]
    from gemini_brain.api.models import ModelInfo
    assert ModelInfo(**m.to_public()).latency_note == m.to_public()["latency_note"]
    assert pub["latency_class"] != "slow" and pub["latency_note"] == ""
    monkeypatch.setattr(settings, "agent_nemotron_model_id", "")
    monkeypatch.setattr(settings, "agent_models", "sonnet-5,haiku-4.5")
    assert "nemotron-3-ultra" not in [x.key for x in models.enabled()]
    monkeypatch.setattr(settings, "agent_models", "sonnet-5,nemotron-3-ultra")
    assert [x.key for x in models.enabled()] == ["sonnet-5", "nemotron-3-ultra"]
