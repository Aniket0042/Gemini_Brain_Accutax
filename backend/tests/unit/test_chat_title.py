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


def test_endpoint_needs_sign_in_and_returns_a_title():
    client = TestClient(app)
    assert client.post("/api/v1/chat-title", json={"question": "hello"}).status_code in (401, 403)
    from gemini_brain.api.auth import create_access_token
    token = create_access_token(user_id=18, email="test@example.com", allowed_org_ids=[27])
    _Adapter.reply = "Top customers by sales"
    with _patched():
        r = client.post("/api/v1/chat-title", json={"question": "Who are my top 5 customers?"},
                        headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 200 and r.json() == {"title": "Top customers by sales"}
    bad = client.post("/api/v1/chat-title", json={"question": ""}, headers={"Authorization": f"Bearer {token}"})
    assert bad.status_code == 422
