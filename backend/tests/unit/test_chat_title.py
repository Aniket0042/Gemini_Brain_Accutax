"""Chat titles: a short topic name from the first question, with a plain fallback."""
from unittest.mock import patch

from fastapi.testclient import TestClient

from gemini_brain.agent import chat_title
from gemini_brain.api.app import app


class _Adapter:
    reply = "Monthly profit and loss, FY2026"
    seen = []

    def __init__(self, *a, **k):
        pass

    def converse(self, system, messages, **kw):
        _Adapter.seen.append(messages[0]["content"][0]["text"])
        if isinstance(_Adapter.reply, Exception):
            raise _Adapter.reply
        return _Adapter.reply


def _patched():
    return patch("gemini_brain.reasoning.bedrock_client.BedrockAdapter", _Adapter)


def test_title_from_the_model():
    _Adapter.reply = "Monthly profit and loss, FY2026"
    with _patched():
        assert chat_title.make_title("Generate our profit and loss statement for this fiscal year by month") \
            == "Monthly profit and loss, FY2026"


def test_title_is_cleaned():
    for raw, want in [('"Top 5 customers by sales."', "Top 5 customers by sales"),
                      ("Title: Aged receivables by customer", "Aged receivables by customer"),
                      ("**Cash position today**\nextra line", "Cash position today"),
                      ("  VAT return, Q3  ", "VAT return, Q3")]:
        assert chat_title.clean_title(raw) == want
    assert chat_title.clean_title("") is None
    assert chat_title.clean_title("ok") is None
    assert chat_title.clean_title("one two three four five six seven eight nine ten eleven twelve thirteen") is None
    long = chat_title.clean_title("revenue " * 12)
    assert long is not None and len(long) <= chat_title.MAX_TITLE_CHARS + 1 and long.endswith("…")


def test_model_failure_falls_back_to_the_question():
    _Adapter.reply = RuntimeError("bedrock down")
    with _patched():
        title = chat_title.make_title("Show aged receivables by customer, grouped into current, 1-30, 31-60, 61-90.")
    assert title == "Show aged receivables by customer, grouped into…"
    assert len(title) <= 51


def test_unusable_reply_falls_back():
    _Adapter.reply = "ok"
    with _patched():
        assert chat_title.make_title("What is our VAT position?") == "What is our VAT position"


def test_fallback_title():
    assert chat_title.fallback_title("") == "New chat"
    assert chat_title.fallback_title("  Who are my top 5 customers?  ") == "Who are my top 5 customers"
    assert chat_title.fallback_title("First one. Second sentence follows here.") == "First one"
    assert chat_title.fallback_title("a" * 80).endswith("…")


def test_card_numbers_are_not_sent():
    _Adapter.reply = "Card payment question"
    _Adapter.seen = []
    with _patched():
        chat_title.make_title("Why was card 4111 1111 1111 1111 charged twice?")
    assert _Adapter.seen and "4111 1111 1111 1111" not in _Adapter.seen[0]


def test_empty_question():
    assert chat_title.make_title("   ") == "New chat"


def _stream(monkeypatch, want_title, answer_delay=0.0):
    import json
    import time
    from gemini_brain.api import routes
    from gemini_brain.api.auth import CurrentUser
    from gemini_brain.api.models import QueryRequest

    def answer(question, orgs, org_meta, *, progress=None, **_):
        time.sleep(answer_delay)
        return {"answer": "ok", "status": "ok", "token_usage": {}, "routing_info": {}, "policy": {}}

    monkeypatch.setattr(routes.agent_preview, "answer", answer)
    user = CurrentUser(user_id=1, email="t@example.com", allowed_org_ids=[24])
    payload = QueryRequest(query="Who are my top 5 customers?", organization_id=24, want_title=want_title)
    return [json.loads(e[len("data: "):]) for e in routes._agent_events(payload, user, [24])]


def test_stream_sends_the_title_when_asked(monkeypatch):
    _Adapter.reply = "Top customers by sales"
    with _patched():
        events = _stream(monkeypatch, True)
    titles = [e for e in events if e.get("type") == "title"]
    assert titles == [{"type": "title", "title": "Top customers by sales"}]
    assert "final_result" in events[-1]


def test_stream_title_arrives_before_the_final_result_even_if_the_answer_is_first(monkeypatch):
    import time

    class Slow(_Adapter):
        def converse(self, *a, **k):
            time.sleep(0.4)
            return "Top customers by sales"

    with patch("gemini_brain.reasoning.bedrock_client.BedrockAdapter", Slow):
        events = _stream(monkeypatch, True, answer_delay=0.0)
    kinds = [e.get("type") or ("final" if "final_result" in e else "status") for e in events]
    assert kinds.index("title") < kinds.index("final")


def test_stream_has_no_title_unless_asked(monkeypatch):
    _Adapter.seen = []
    with _patched():
        events = _stream(monkeypatch, False)
    assert not [e for e in events if e.get("type") == "title"]
    assert _Adapter.seen == []


def test_a_slow_title_does_not_hold_the_answer(monkeypatch):
    import time
    from gemini_brain.api import routes

    class VerySlow(_Adapter):
        def converse(self, *a, **k):
            time.sleep(3)
            return "Too late"

    monkeypatch.setattr(routes, "TITLE_WAIT_SECONDS", 0.2)
    started = time.monotonic()
    with patch("gemini_brain.reasoning.bedrock_client.BedrockAdapter", VerySlow):
        events = _stream(monkeypatch, True)
    assert time.monotonic() - started < 2
    assert "final_result" in events[-1] and not [e for e in events if e.get("type") == "title"]


def test_report_title_from_the_model_and_none_on_failure(monkeypatch):
    import importlib
    from gemini_brain.reasoning import bedrock_client
    real = importlib.reload(chat_title)  # the conftest stub is on the old module object

    class Fake:
        def __init__(self, *a, **k): pass
        def converse(self, system, messages, **kw):
            assert "document" in system and "Generate a detailed" in messages[0]["content"][0]["text"]
            return 'Title: "Quarterly Profit and Loss with Trends".'
    monkeypatch.setattr(bedrock_client, "BedrockAdapter", Fake)
    assert real.make_report_title("Generate a detailed profit and loss report for this quarter with trend analysis") \
        == "Quarterly Profit and Loss with Trends"

    class Broken(Fake):
        def converse(self, *a, **k): raise RuntimeError("down")
    monkeypatch.setattr(bedrock_client, "BedrockAdapter", Broken)
    assert real.make_report_title("Generate a detailed P&L") is None
    assert real.make_report_title("") is None
