"""Write-only final writer (Gemma 4): Sonnet runs the tools, Gemma writes the answer, Sonnet's answer is the fallback."""
import time

import pytest

from gemini_brain.agent import final_writer, loop, models, preview
from gemini_brain.config.constants import GEMMA4_26B_ID, SONNET5_ID
from gemini_brain.reasoning.openai_compat_client import OpenAICompatAdapter, ProviderError

from tests.unit.test_agent import ORGS, META, FakeAdapter, final, tool_use  # noqa: F401  (agent fixture below)
from tests.unit.test_agent import agent, _no_presidio  # noqa: F401


class FakeWriter:
    """The final writer's model: records what it got and replies with `reply` (or raises it)."""
    reply = "Gemma: Org One earned AED 5,809,352."
    made = []

    def __init__(self, model_id):
        self.model_id, self.calls, self.got = model_id, 0, None
        FakeWriter.made.append(self)

    def converse(self, system, messages, temperature=0.0, max_tokens=0, purpose=""):
        self.calls += 1
        self.got = {"system": system, "messages": messages, "purpose": purpose}
        if isinstance(FakeWriter.reply, Exception):
            raise FakeWriter.reply
        return FakeWriter.reply

    def get_token_usage(self):
        return {"llm_calls": self.calls, "cost_usd": 0.001}


@pytest.fixture
def writer(monkeypatch):
    FakeWriter.made, FakeWriter.reply = [], "Gemma: Org One earned AED 5,809,352."
    monkeypatch.setattr(final_writer, "_make_adapter", FakeWriter)
    return FakeWriter


# ── The conversation the writer gets ─────────────────────────────────────────

def test_tool_calls_and_results_become_text_and_the_planners_answer_is_dropped():
    messages = [
        {"role": "user", "content": [{"text": "Revenue this year?"}]},
        {"role": "assistant", "content": [{"toolUse": {"toolUseId": "t1", "name": "query_metrics",
                                                       "input": {"view": "pnl"}}}]},
        {"role": "user", "content": [{"toolResult": {"toolUseId": "t1", "status": "success",
                                                     "content": [{"json": {"rows": [{"revenue": "5809352.00"}]}}]}}]},
        {"role": "assistant", "content": [{"text": "Sonnet's answer."}]},
    ]
    out = final_writer.plain_messages(messages)
    assert [m["role"] for m in out] == ["user", "assistant", "user"]
    assert out[1]["content"][0]["text"] == '[Tool call] query_metrics {"view":"pnl"}'
    assert out[2]["content"][0]["text"].startswith("[Tool result: query_metrics] ")
    assert "5809352.00" in out[2]["content"][0]["text"]
    assert all("Sonnet's answer" not in c["text"] for m in out for c in m["content"])
    assert all("toolUse" not in c and "toolResult" not in c for m in out for c in m["content"])


def test_tool_errors_are_marked_and_long_results_cut():
    messages = [
        {"role": "user", "content": [{"text": "q"}]},
        {"role": "assistant", "content": [{"toolUse": {"toolUseId": "a", "name": "list_documents", "input": {}}},
                                          {"toolUse": {"toolUseId": "b", "name": "query_metrics", "input": {}}}]},
        {"role": "user", "content": [
            {"toolResult": {"toolUseId": "a", "status": "success", "content": [{"text": "x" * 30000}]}},
            {"toolResult": {"toolUseId": "b", "status": "error", "content": [{"json": {"error": "bad"}}]}}]},
    ]
    text = final_writer.plain_messages(messages)[-1]["content"][0]["text"]
    assert "[Tool error: query_metrics]" in text and "result cut here" in text
    assert len(text) < 30000


# ── write() ──────────────────────────────────────────────────────────────────

def _convo():
    return [{"role": "user", "content": [{"text": "Revenue?"}]},
            {"role": "assistant", "content": [{"text": "Sonnet answer"}]}]


def test_write_uses_the_models_text_with_no_tools_and_no_google_tool_rules(writer):
    done = final_writer.write(GEMMA4_26B_ID, "SYSTEM", _convo(), time.monotonic() + 60)
    assert done.used and done.text.startswith("Gemma:") and done.reason == "ok"
    w = writer.made[0]
    assert w.got["system"].startswith("SYSTEM") and final_writer.WRITER_NOTE in w.got["system"]
    assert w.got["messages"] == [{"role": "user", "content": [{"text": "Revenue?"}]}]
    assert w.extra_rules is False and w.timeout_seconds <= final_writer.MAX_CALL_SECONDS


@pytest.mark.parametrize("reply,reason", [
    (ProviderError(429, "quota exceeded"), "busy"),
    (RuntimeError("Read timed out"), "too_slow"),
    (RuntimeError("boom"), "error"),
    ("   ", "empty"),
])
def test_write_failures_keep_the_planners_answer(writer, reply, reason):
    writer.reply = reply
    done = final_writer.write(GEMMA4_26B_ID, "S", _convo(), time.monotonic() + 60)
    assert not done.used and done.text is None and done.reason == reason


def test_no_time_or_too_large_skips_the_model(writer, monkeypatch):
    assert final_writer.write(GEMMA4_26B_ID, "S", _convo(), time.monotonic() + 2).reason == "no_time"
    monkeypatch.setattr(final_writer.settings, "agent_final_writer_max_chars", 10)
    assert final_writer.write(GEMMA4_26B_ID, "S" * 50, _convo(), time.monotonic() + 60).reason == "too_large"
    assert writer.made == []


def test_the_adapter_overrides_change_nothing_by_default():
    a = OpenAICompatAdapter(GEMMA4_26B_ID)
    assert a.extra_rules is True and a.timeout_seconds is None and a.max_attempts is None
    assert a._addendum()          # Google rules still added for the normal agent path
    a.extra_rules = False
    assert a._addendum() == ""


# ── In the loop ──────────────────────────────────────────────────────────────

def test_the_loop_runs_sonnet_then_gemma_writes_the_answer(agent, writer):
    FakeAdapter.script = [tool_use("query_metrics", {"view": "pnl"}), final("Sonnet: AED 5,809,352.")]
    result = loop.run_agent("Revenue?", ORGS, META, model_id="planner", answer_model_id="planner",
                            final_writer_id=GEMMA4_26B_ID)
    assert [c["model"] for c in FakeAdapter.log] == ["planner", "planner"]
    assert result.answer.startswith("Gemma:")
    assert result.final_writer["used"] is True and result.final_writer["model"] == GEMMA4_26B_ID
    assert result.verification["grounded"] is True           # Gemma's figures are checked like any answer
    sent = writer.made[0].got["messages"]
    assert "[Tool result: query_metrics]" in sent[-1]["content"][0]["text"]
    assert result.usage["cost_usd"] == pytest.approx(0.001)  # the writer's cost is counted


def test_the_loop_keeps_sonnets_answer_when_gemma_fails(agent, writer):
    writer.reply = ProviderError(429, "quota")
    FakeAdapter.script = [tool_use("query_metrics", {}), final("Sonnet: AED 5,809,352.")]
    result = loop.run_agent("Revenue?", ORGS, META, model_id="planner", final_writer_id=GEMMA4_26B_ID)
    assert result.status == "ok" and result.answer.startswith("Sonnet:")
    assert result.final_writer == {"model": GEMMA4_26B_ID, "used": False, "reason": "busy",
                                   "ms": result.final_writer["ms"]}


def test_without_a_final_writer_the_loop_is_unchanged(agent, writer):
    FakeAdapter.script = [tool_use("query_metrics", {}), final("Sonnet: AED 5,809,352.")]
    result = loop.run_agent("Revenue?", ORGS, META, model_id="planner", answer_model_id="writer")
    assert [c["model"] for c in FakeAdapter.log] == ["planner", "writer"]
    assert result.answer.startswith("Sonnet:") and result.final_writer == {} and writer.made == []


def test_a_failed_run_never_calls_the_writer(agent, writer, monkeypatch):
    monkeypatch.setattr(loop, "_converse", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("bedrock down")))
    result = loop.run_agent("Revenue?", ORGS, META, final_writer_id=GEMMA4_26B_ID)
    assert result.status == "error" and writer.made == []


# ── Picker wiring and labels ─────────────────────────────────────────────────

def test_gemma_4_entries_are_write_only_on_sonnet_and_others_are_not():
    assert models.get("gemma-4").planner().key == "sonnet-5"
    assert models.get("gemma-4-31b").planner().key == "sonnet-5"
    for key in ("sonnet-5", "haiku-4.5", "haiku-3", "luna", "gemma-3", "gemini-4-neon", "gemini-4-carbon",
                "gemini-4-hydrogen"):
        assert models.get(key).planner() is None


def _fake_run(monkeypatch, seen, writer_info, route="tools"):
    def run(question, orgs, meta, **kw):
        seen.update(kw)
        return loop.AgentResult(answer="AED 10.", status="ok", route=route, final_writer=writer_info)
    monkeypatch.setattr(loop, "run_agent", run)


def test_picking_gemma_sends_sonnet_as_planner_and_gemma_as_writer(monkeypatch):
    seen = {}
    _fake_run(monkeypatch, seen, {"model": GEMMA4_26B_ID, "used": True, "reason": "ok", "ms": 900})
    out = preview.answer("Revenue?", [24], lambda: {}, session_id=None, user_id=1,
                         model_key="gemma-4", allowed_models=["sonnet-5", "gemma-4"])
    assert seen["model_id"] == seen["answer_model_id"] == SONNET5_ID
    assert seen["final_writer_id"] == GEMMA4_26B_ID
    assert out["policy"]["model_label"] == "Gemma 4 26B · figures by Claude Sonnet 5"
    assert out["routing_info"]["bedrock_model"] == GEMMA4_26B_ID
    assert out["answer"] == "AED 10."


def test_a_gemma_fallback_says_so_under_the_answer(monkeypatch):
    _fake_run(monkeypatch, {}, {"model": GEMMA4_26B_ID, "used": False, "reason": "busy", "ms": 0})
    out = preview.answer("Revenue?", [24], lambda: {}, session_id=None, user_id=1,
                         model_key="gemma-4", allowed_models=["sonnet-5", "gemma-4"])
    assert out["answer"].startswith("AED 10.")
    assert "Gemma 4 26B could not write this answer (it is busy right now), so Claude Sonnet 5 wrote it." in out["answer"]
    assert out["policy"]["model_label"] == "Claude Sonnet 5"
    assert out["routing_info"]["bedrock_model"] == SONNET5_ID


def test_other_picked_models_get_no_writer(monkeypatch):
    seen = {}
    _fake_run(monkeypatch, seen, {})
    out = preview.answer("Revenue?", [24], lambda: {}, session_id=None, user_id=1,
                         model_key="gemini-4-neon", allowed_models=["sonnet-5", "gemini-4-neon"])
    assert "final_writer_id" not in seen and out["answer"] == "AED 10."
    assert out["policy"]["model_label"] == "Gemini 4 Neon"


# ── Google models: longer deadline, empty replies ────────────────────────────

def _spy_deadline(monkeypatch):
    seen = {}
    real = loop.tools.ToolContext

    def ctx(*a, **k):
        seen["left"] = k["deadline"] - time.monotonic()
        return real(*a, **k)
    monkeypatch.setattr(loop.tools, "ToolContext", ctx)
    return seen


def test_google_models_get_the_longer_deadline_and_others_keep_75_seconds(agent, monkeypatch):
    seen = _spy_deadline(monkeypatch)
    FakeAdapter.script = [final("AED 1.")]
    loop.run_agent("Hello", ORGS, META, model_id="planner", answer_model_id="planner")
    assert 70 < seen["left"] <= 75
    loop.run_agent("Hello", ORGS, META, model_id="gemini-api/gemini-4-neon", answer_model_id="gemini-api/gemini-4-neon")
    assert 115 < seen["left"] <= 120
    loop.run_agent("Hello", ORGS, META, model_id="gemini-api/gemini-4-neon", deadline_seconds=40)  # a caller's own limit
    assert 35 < seen["left"] <= 40


def test_a_gemma_writer_run_keeps_the_planners_75_seconds(agent, monkeypatch):
    seen = _spy_deadline(monkeypatch)
    FakeAdapter.script = [final("AED 1.")]
    loop.run_agent("Hello", ORGS, META, model_id="planner", answer_model_id="planner",
                   final_writer_id=GEMMA4_26B_ID)
    assert 70 < seen["left"] <= 75


def _empty():
    # A new dict each time: the loop writes a placeholder into an empty reply it keeps in the conversation.
    return {"stopReason": "end_turn", "output": {"message": {"role": "assistant", "content": []}}}


def test_an_empty_reply_is_asked_again_and_a_later_answer_is_used(agent):
    FakeAdapter.script = [tool_use("query_metrics", {}), _empty(), _empty(), final("Revenue is AED 5,809,352.")]
    result = loop.run_agent("Revenue?", ORGS, META)
    assert result.status == "ok" and result.answer.startswith("Revenue is")
    asked = [c["last"] for c in FakeAdapter.log]
    assert loop.SHORTER in asked and loop.EMPTY_AGAIN in asked


def test_an_answer_that_stays_empty_is_a_failed_answer_not_ok(agent):
    FakeAdapter.script = [tool_use("query_metrics", {}), _empty(), _empty(), _empty()]
    result = loop.run_agent("Revenue?", ORGS, META)
    assert result.status == "error" and result.answer == ""
    assert preview._status_and_notice(result)[0] == "failed"
