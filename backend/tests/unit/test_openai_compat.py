"""Google models (Gemma 4, Gemini 4) through the OpenAI-style adapter: Converse <-> OpenAI conversion, retries, the
Gemini-only prompt lines, routing by model id, and a whole agent turn against a fake Gemini API. Claude models must
keep the Bedrock adapter and the unchanged system prompt."""
import json

import httpx
import pytest

from gemini_brain.agent import law, loop, models
from gemini_brain.agent.prompt_gemini import GOOGLE_RULES, addendum_for
from gemini_brain.config.constants import GEMMA4_26B_ID, HAIKU45_ID, SONNET5_ID
from gemini_brain.config.settings import settings
from gemini_brain.reasoning import openai_compat_client as oc
from gemini_brain.reasoning.bedrock_client import BedrockAdapter


@pytest.fixture(autouse=True)
def _isolated(monkeypatch):
    monkeypatch.setattr(loop, "_no_cache", set())
    monkeypatch.setattr(loop, "redact_pii", lambda text: (text, {}))
    monkeypatch.setattr(settings, "gemini_api_key", "test-key")
    monkeypatch.setattr(settings, "gemini_max_attempts", 3)
    monkeypatch.setattr(oc.time, "sleep", lambda s: None)
    monkeypatch.setattr(oc, "_meter", lambda *a, **k: None, raising=False)


def fake_api(monkeypatch, replies):
    """Serve `replies` (status, json) in order; returns the request bodies sent."""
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


def completion(content=None, tool_calls=None, finish="stop", prompt=100, out=20):
    msg = {"role": "assistant", "content": content}
    if tool_calls:
        msg["tool_calls"] = tool_calls
    return {"choices": [{"message": msg, "finish_reason": finish}],
            "usage": {"prompt_tokens": prompt, "completion_tokens": out}}


# ── routing ───────────────────────────────────────────────────────────────────

def test_only_gemini_api_ids_leave_bedrock():
    assert oc.is_openai_compat(GEMMA4_26B_ID)
    for bedrock_id in (SONNET5_ID, HAIKU45_ID, "google.gemma-3-27b-it", "in.openai.gpt-5.6-luna", "", None):
        assert not oc.is_openai_compat(bedrock_id)
    assert type(oc.make_adapter(SONNET5_ID)) is BedrockAdapter
    assert isinstance(oc.make_adapter(GEMMA4_26B_ID), oc.OpenAICompatAdapter)
    assert oc.make_adapter(GEMMA4_26B_ID).api_model == "gemma-4-26b-a4b-it"


def test_claude_models_keep_caching_and_google_models_send_none():
    assert models.caches(SONNET5_ID) and models.caches(HAIKU45_ID)
    for key in ("gemma-4", "gemma-4-31b", "gemini-4-neon", "gemini-4-carbon", "gemini-4-hydrogen"):
        m = models.get(key)
        assert m.bedrock_id().startswith("gemini-api/") and not models.caches(m.bedrock_id())
        assert m.to_public()["provider"] == "google"
    assert models.get("sonnet-5").to_public()["provider"] == "bedrock"


def test_google_models_are_off_unless_listed(monkeypatch):
    monkeypatch.setattr(settings, "agent_models", "sonnet-5,haiku-4.5,haiku-3")
    assert not [m for m in models.enabled() if m.bedrock_id().startswith("gemini-api/")]
    monkeypatch.setattr(settings, "agent_models", "sonnet-5,gemma-4")
    assert [m.key for m in models.enabled()] == ["sonnet-5", "gemma-4"]


# ── prompt ────────────────────────────────────────────────────────────────────

def test_the_gemini_lines_go_only_to_google_models(monkeypatch):
    assert addendum_for("gemma-4-26b-a4b-it") == GOOGLE_RULES == addendum_for("gemini-4-neon")
    assert addendum_for("claude-sonnet-5") == ""
    sent = fake_api(monkeypatch, [(200, completion("AED 5."))])
    oc.OpenAICompatAdapter(GEMMA4_26B_ID).converse_with_tools(
        [{"text": "BASE PROMPT"}, {"cachePoint": {"type": "default"}}],
        [{"role": "user", "content": [{"text": "Revenue?"}]}], [{"toolSpec": {"name": "t", "inputSchema": {"json": {}}}},
                                                                {"cachePoint": {"type": "default"}}])
    system = sent[0]["body"]["messages"][0]
    assert system["role"] == "system" and system["content"] == "BASE PROMPT" + GOOGLE_RULES
    assert [t["function"]["name"] for t in sent[0]["body"]["tools"]] == ["t"]   # cache points dropped


def test_the_claude_path_gets_the_prompt_unchanged(monkeypatch):
    """Same run, Claude model: the Bedrock adapter is used and receives the system prompt without the Gemini lines."""
    got = []

    class Adapter:
        def __init__(self, model_id, label=""):
            self.model_id = model_id

        def converse_with_tools(self, system, messages, tools_, max_tokens=0, purpose=""):
            got.append(system)
            return {"stopReason": "end_turn", "output": {"message": {"role": "assistant", "content": [{"text": "AED 1."}]}}}

        def get_token_usage(self):
            return {}

    monkeypatch.setattr(loop, "BedrockAdapter", Adapter)
    monkeypatch.setattr(loop.tools, "specs", lambda ctx: [{"toolSpec": {"name": "query_metrics"}}])
    monkeypatch.setattr(loop.law, "answer", lambda *a, **k: None)
    loop.run_agent("Revenue?", [24], {}, model_id=SONNET5_ID, answer_model_id=SONNET5_ID)
    text = "".join(b.get("text", "") for b in got[0])
    assert got and "Extra rules for this model" not in text


# ── conversion ────────────────────────────────────────────────────────────────

def test_converse_messages_become_openai_messages_with_tool_results_after_the_calls():
    msgs = [
        {"role": "user", "content": [{"text": "Revenue 2025?"}]},
        {"role": "assistant", "content": [{"text": "Checking."},
                                          {"toolUse": {"toolUseId": "c1", "name": "get", "input": {"year": 2025}}}]},
        {"role": "user", "content": [{"toolResult": {"toolUseId": "c1", "content": [{"json": {"v": "1,000.00"}}],
                                                     "status": "success"}},
                                     {"text": "Wrap up now."}]},
    ]
    out = oc.to_openai_messages("SYS", msgs)
    assert [m["role"] for m in out] == ["system", "user", "assistant", "tool", "user"]
    assert out[2]["tool_calls"][0] == {"id": "c1", "type": "function",
                                       "function": {"name": "get", "arguments": '{"year": 2025}'}}
    assert out[3] == {"role": "tool", "tool_call_id": "c1", "content": '{"v": "1,000.00"}'}
    assert out[4]["content"] == "Wrap up now."


def test_a_failed_tool_says_error():
    out = oc.to_openai_messages("", [{"role": "user", "content": [{"toolResult": {
        "toolUseId": "c", "content": [{"json": {"error": "bad period"}}], "status": "error"}}]}])
    assert out[0]["content"].startswith("ERROR: ")


def test_an_openai_reply_becomes_a_converse_reply():
    resp = oc.to_converse_response(completion(None, [
        {"id": "x1", "type": "function", "function": {"name": "get", "arguments": '{"year": 2025}'}},
        {"type": "function", "function": {"name": "get", "arguments": "not json"}}], finish="tool_calls"))
    content = resp["output"]["message"]["content"]
    assert resp["stopReason"] == "tool_use"
    assert content[0]["toolUse"] == {"toolUseId": "x1", "name": "get", "input": {"year": 2025}}
    assert content[1]["toolUse"]["toolUseId"].startswith("call_")        # a missing id is made up
    assert content[1]["toolUse"]["input"] == {"_unparsed_arguments": "not json"}
    assert resp["usage"] == {"inputTokens": 100, "outputTokens": 20, "totalTokens": 120}
    assert oc.to_converse_response(completion("cut", finish="length"))["stopReason"] == "max_tokens"
    assert oc.to_converse_response(completion("done"))["stopReason"] == "end_turn"


def test_thought_signatures_go_back_with_their_tool_calls():
    oc.to_converse_response(completion(None, [{"id": "sig1", "type": "function", "extra_content": {"google": {"thought_signature": "abc"}},
                                               "function": {"name": "get", "arguments": "{}"}}], finish="tool_calls"))
    out = oc.to_openai_messages("", [{"role": "assistant", "content": [
        {"toolUse": {"toolUseId": "sig1", "name": "get", "input": {}}}]}])
    assert out[0]["tool_calls"][0]["extra_content"] == {"google": {"thought_signature": "abc"}}


# ── calls ─────────────────────────────────────────────────────────────────────

def test_busy_answers_are_retried_and_usage_is_counted(monkeypatch):
    sent = fake_api(monkeypatch, [(503, {"error": {"message": "high demand"}}), (200, completion("OK", prompt=10, out=2))])
    adapter = oc.OpenAICompatAdapter(GEMMA4_26B_ID)
    assert adapter.converse("sys", [{"role": "user", "content": [{"text": "hi"}]}]) == "OK"
    assert len(sent) == 2 and sent[0]["auth"] == "Bearer test-key"
    assert sent[0]["url"].endswith("/v1beta/openai/chat/completions") and sent[0]["body"]["model"] == "gemma-4-26b-a4b-it"
    usage = adapter.get_token_usage()
    assert usage["input_tokens"] == 10 and usage["output_tokens"] == 2 and usage["llm_calls"] == 1


def test_a_refusal_is_not_retried_and_raises(monkeypatch):
    sent = fake_api(monkeypatch, [(400, {"error": {"message": "bad request"}})])
    with pytest.raises(oc.ProviderError, match="400: bad request"):
        oc.OpenAICompatAdapter(GEMMA4_26B_ID).converse("sys", [{"role": "user", "content": [{"text": "hi"}]}])
    assert len(sent) == 1


def test_still_busy_after_all_tries_raises(monkeypatch):
    fake_api(monkeypatch, [(429, {"error": {"message": "quota"}})] * 3)
    with pytest.raises(oc.ProviderError, match="429"):
        oc.OpenAICompatAdapter(GEMMA4_26B_ID).converse("sys", [{"role": "user", "content": [{"text": "hi"}]}])


def test_no_key_fails_without_a_call(monkeypatch):
    monkeypatch.setattr(settings, "gemini_api_key", "")
    sent = fake_api(monkeypatch, [])
    with pytest.raises(oc.ProviderError, match="GEMINI_API_KEY"):
        oc.OpenAICompatAdapter(GEMMA4_26B_ID).converse("sys", [{"role": "user", "content": [{"text": "hi"}]}])
    assert sent == []


# ── a whole agent turn ────────────────────────────────────────────────────────

def test_an_agent_turn_on_gemma_4_calls_the_tool_and_answers_from_it(monkeypatch):
    sent = fake_api(monkeypatch, [
        (200, completion(None, [{"id": "t1", "type": "function",
                                 "function": {"name": "query_metrics", "arguments": '{"metric": "revenue"}'}}],
                         finish="tool_calls")),
        (200, completion("Revenue was AED 1,234.50.")),
    ])
    monkeypatch.setattr(loop.tools, "specs", lambda ctx: [{"toolSpec": {"name": "query_metrics", "description": "d",
                                                                        "inputSchema": {"json": {"type": "object"}}}}])
    monkeypatch.setattr(loop.law, "answer", lambda *a, **k: None)
    ran = []

    def run_tools(allowed, ctx):
        ran.extend(allowed)
        return {u["toolUseId"]: ({"rows": [{"revenue": "1,234.50"}], "row_count": 1}, True, 5) for u in allowed}

    monkeypatch.setattr(loop, "_run_tools", run_tools)
    result = loop.run_agent("Revenue?", [24], {}, model_id=GEMMA4_26B_ID, answer_model_id=GEMMA4_26B_ID)
    assert result.status == "ok" and result.answer == "Revenue was AED 1,234.50."
    assert ran[0]["name"] == "query_metrics" and ran[0]["input"] == {"metric": "revenue"}
    second = sent[1]["body"]["messages"]
    assert second[-1] == {"role": "tool", "tool_call_id": "t1", "content": '{"rows": [{"revenue": "1,234.50"}], "row_count": 1}'}
    assert result.usage.get("llm_calls") == 2


def test_the_law_route_uses_the_google_adapter_only_for_a_google_model(monkeypatch):
    made = []
    monkeypatch.setattr(oc, "make_adapter", lambda model_id, label="", bedrock_cls=None: made.append(model_id) or (_ for _ in ()).throw(RuntimeError("stop")))
    law.answer("What is the VAT rate in the UAE?", [{"role": "user", "content": [{"text": "x"}]}],
               model_id=GEMMA4_26B_ID)
    assert made in ([], [GEMMA4_26B_ID])   # [] when the knowledge base is not configured in this environment


def test_reasoning_written_into_the_reply_is_dropped():
    reply = oc.to_converse_response(completion("<thought>The tool said 5.</thought>Revenue was AED 5."))
    assert reply["output"]["message"]["content"] == [{"text": "Revenue was AED 5."}]
    assert oc.strip_thoughts("<THINK>a\nb</THINK>\n\nAED 5 <b>x</b>") == "AED 5 <b>x</b>"
    assert oc.strip_thoughts("<thought>never closed") == ""
    only_thought = oc.to_converse_response(completion("<thought>x</thought>"))
    assert only_thought["output"]["message"]["content"] == []   # the agent then asks again for a written answer


# ── token accounting and reasoning effort (token optimisation) ───────────────

def test_cached_prompt_tokens_are_split_out_as_cache_reads():
    usage = oc.converse_usage({"prompt_tokens": 14353, "completion_tokens": 10, "total_tokens": 14363,
                               "prompt_tokens_details": {"cached_tokens": 12284}})
    assert usage["inputTokens"] == 2069
    assert usage["cacheReadInputTokens"] == 12284
    assert usage["outputTokens"] == 10


def test_hidden_thinking_tokens_count_as_output():
    usage = oc.converse_usage({"prompt_tokens": 14390, "completion_tokens": 21, "total_tokens": 14551})
    assert usage["outputTokens"] == 21 + 140
    assert usage["thinkingTokens"] == 140
    assert "cacheReadInputTokens" not in usage
    # An explicit reasoning count wins over the gap.
    explicit = oc.converse_usage({"prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 150,
                                  "completion_tokens_details": {"reasoning_tokens": 30}})
    assert explicit["outputTokens"] == 50


def test_usage_with_no_details_is_unchanged():
    usage = oc.converse_usage({"prompt_tokens": 500, "completion_tokens": 40, "total_tokens": 540})
    assert usage == {"inputTokens": 500, "outputTokens": 40, "totalTokens": 540}
    assert oc.converse_usage({}) == {"inputTokens": 0, "outputTokens": 0, "totalTokens": 0}


def test_reasoning_effort_is_sent_only_to_gemini_by_role(monkeypatch):
    monkeypatch.setattr(settings, "gemini_effort_planner", "low")
    monkeypatch.setattr(settings, "gemini_effort_writer", "medium")
    assert oc._effort_for("gemini-4-neon", "agent") == "low"
    assert oc._effort_for("gemini-4-neon", "agent-answer") == "medium"
    assert oc._effort_for("gemini-4-neon", "agent-writer") == "medium"
    assert oc._effort_for("gemma-4-26b-a4b-it", "agent") == ""
    monkeypatch.setattr(settings, "gemini_effort_planner", "")
    assert oc._effort_for("gemini-4-neon", "agent") == ""
    monkeypatch.setattr(settings, "gemini_effort_planner", "bogus")
    assert oc._effort_for("gemini-4-neon", "agent") == ""


def test_gemini_output_cap_raises_max_tokens_but_not_for_gemma(monkeypatch):
    monkeypatch.setattr(settings, "gemini_output_cap", 8000)
    sent = []
    monkeypatch.setattr(oc.OpenAICompatAdapter, "_post", lambda self, body: sent.append(body["max_tokens"]) or completion("ok"))
    oc.OpenAICompatAdapter("gemini-api/gemini-4-neon").converse("sys", [{"role": "user", "content": [{"text": "q"}]}], max_tokens=3000)
    oc.OpenAICompatAdapter("gemini-api/gemma-4-26b-a4b-it").converse("sys", [{"role": "user", "content": [{"text": "q"}]}], max_tokens=3000)
    oc.OpenAICompatAdapter("gemini-api/gemini-4-neon").converse("sys", [{"role": "user", "content": [{"text": "q"}]}], max_tokens=12000)
    assert sent == [8000, 3000, 12000]
