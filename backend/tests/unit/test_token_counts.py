"""KAN-211: the tokens on screen are the ones the models report, cached prompt tokens included."""
from __future__ import annotations

import datetime as dt
import sqlite3

import pytest

from gemini_brain.agent import preview
from gemini_brain.api.models import TokenUsageSchema
from gemini_brain.usage import ledger, limits, store

SONNET = "in.anthropic.claude-sonnet-5"
HAIKU = "in.anthropic.claude-haiku-4-5-20251001-v1:0"
MONTH = dt.datetime(2026, 12, 1, tzinfo=dt.timezone.utc)


@pytest.fixture
def usage_tables(monkeypatch):
    """The usage tables in SQLite, so the queries really run. Event 1 is paid by two owners, event 2 by one."""
    conn = sqlite3.connect(":memory:")
    conn.executescript("""
        CREATE TABLE ai_usage_events (id INTEGER PRIMARY KEY, created_at TEXT, kind TEXT, status TEXT, model_mode TEXT,
            calls INT, input_tokens INT, output_tokens INT, cache_read_tokens INT, cache_write_tokens INT, models TEXT,
            organization_ids TEXT, session_id TEXT, user_id INT);
        CREATE TABLE ai_usage_charges (event_id INT, owner_user_id INT, user_id INT, credits REAL, created_at TEXT);
        INSERT INTO ai_usage_events VALUES
            (1, '2026-12-24', 'agent_answer', 'ok', 'full', 2, 511, 210, 25749, 25749, NULL, NULL, 's1', 26),
            (2, '2026-12-24', 'agent_answer', 'error', 'lite', 1, 100, 10, 0, 0, NULL, NULL, 's1', 26);
        INSERT INTO ai_usage_charges VALUES (1, 7, 26, 30, '2026-12-24'), (1, 9, 26, 30, '2026-12-24'),
            (2, 7, 26, 5, '2026-12-24');
    """)

    def run(sql, params=(), fetch=None):
        cur = conn.execute(sql.replace("public.", "").replace("%s", "?"),
                           [p.isoformat() if isinstance(p, dt.datetime) else p for p in params])
        return cur.fetchone() if fetch == "one" else cur.fetchall()
    monkeypatch.setattr(store, "_run", run)
    monkeypatch.setattr(store, "_COUNTED", "e.status <> 'running'")


def test_an_event_paid_by_two_owners_counts_its_tokens_once(usage_tables):
    totals = store.user_events(26, MONTH)["totals"]
    assert (totals["input_tokens"], totals["output_tokens"], totals["cached_tokens"]) == (611, 220, 51498)
    assert totals["events"] == 2 and totals["credits"] == 65 and totals["lite_events"] == 1 and totals["not_ok"] == 1


def test_a_reopened_chat_counts_cached_tokens(usage_tables):
    assert store.session_tokens("s1", 26) == {"input_tokens": 611, "output_tokens": 220, "cache_read_tokens": 25749,
                                              "cache_write_tokens": 25749}
    assert store.session_tokens("other", 26)["cache_read_tokens"] == 0


def test_a_live_answer_counts_every_model_call(monkeypatch):
    monkeypatch.setattr(ledger, "recording", lambda: True)
    monkeypatch.setattr(ledger, "db_on", lambda: False)
    monkeypatch.setattr(ledger, "_finish", lambda s: None)
    monkeypatch.setattr(limits, "check", lambda *a: limits.Decision())

    def fake_answer(*a, **k):
        ledger.add_call(SONNET, "agent", "agent", {"inputTokens": 511, "outputTokens": 210, "cacheReadInputTokens": 25749,
                                                   "cacheWriteInputTokens": 25749})
        ledger.add_call(HAIKU, "title", "title", {"inputTokens": 279, "outputTokens": 12})
        return {"status": "ok", "token_usage": {"input_tokens": 511, "output_tokens": 210, "elapsed_seconds": 4.2}}
    monkeypatch.setattr(preview, "_answer", fake_answer)
    used = preview.answer("Output VAT?", [24], lambda: {}, session_id=None, user_id=26)["token_usage"]
    assert (used["input_tokens"], used["output_tokens"], used["llm_calls"]) == (790, 222, 2)
    assert used["cache_read_tokens"] == used["cache_write_tokens"] == 25749 and used["elapsed_seconds"] == 4.2


def test_without_a_ledger_the_agents_own_count_stays():
    assert ledger.tokens_so_far(None) == {}
    assert ledger.tokens_so_far(ledger.Scope("agent_answer", 1, [24])) == {}


def test_the_api_keeps_cached_tokens():
    assert TokenUsageSchema(cache_read_tokens=5, cache_write_tokens=6).model_dump()["cache_read_tokens"] == 5
