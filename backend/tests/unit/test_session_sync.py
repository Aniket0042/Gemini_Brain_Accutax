"""Chat threads listed from the DB: paging, cheap counts, server titles, transcript paging."""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from gemini_brain.api.app import app
from gemini_brain.api.auth import create_access_token
from gemini_brain.memory import session_memory

SID = str(uuid.uuid4())


def _bearer(allowed: List[int]) -> dict:
    token = create_access_token(user_id=7, email="u@example.com", allowed_org_ids=allowed)
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def client():
    return TestClient(app)


class FakeCursor:
    def __init__(self, rows=None, rowcount=1):
        self.rows = rows or []
        self.rowcount = rowcount
        self.executed: List[tuple] = []

    def execute(self, sql, params=None):
        self.executed.append((sql, params))

    def fetchall(self):
        return self.rows

    def close(self):
        pass


class FakeConn:
    def __init__(self, cur):
        self.cur = cur
        self.committed = False

    def cursor(self):
        return self.cur

    def commit(self):
        self.committed = True

    def rollback(self):
        pass

    def close(self):
        pass


def _fake_db(monkeypatch, cur) -> FakeConn:
    conn = FakeConn(cur)
    monkeypatch.setattr(session_memory, "get_connection", lambda db_name="": conn)
    return conn


def _row(i: int) -> Dict[str, Any]:
    return {"id": str(uuid.uuid4()), "user_id": 7, "organization_id": 5, "organization_ids": [5],
            "name": f"Chat {i}", "message_count": 2, "cursor": f"2026-12-0{i}T00:00:00+00:00|{uuid.uuid4()}"}


# ── Cursor helpers ───────────────────────────────────────────────────────────

def test_cursor_round_trip():
    stamp = datetime(2026, 12, 7, 10, 30, 1, 123456, tzinfo=timezone.utc)
    cursor = session_memory.session_cursor(stamp, SID)
    assert session_memory.parse_session_cursor(cursor) == (stamp.isoformat(), SID)


@pytest.mark.parametrize("bad", [None, "", "nope", "2026-12-07|not-a-uuid", f"yesterday|{SID}", f"|{SID}"])
def test_bad_cursor_is_ignored(bad):
    assert session_memory.parse_session_cursor(bad) is None


# ── Listing SQL ──────────────────────────────────────────────────────────────

def test_listing_counts_only_the_page_and_skips_empty_threads(monkeypatch):
    cur = FakeCursor(rows=[])
    _fake_db(monkeypatch, cur)
    session_memory.list_sessions_for_user_org(7, None, limit=31, allowed_org_ids=[5])
    sql, params = cur.executed[-1]
    assert "GROUP BY" not in sql  # no count over the whole messages table
    assert "WITH page AS" in sql and "EXISTS (SELECT 1 FROM public.model_arena_chat_messages" in sql
    assert params == (7, session_memory.INCOGNITO_NAME, [5], 31)


def test_listing_pages_with_cursor(monkeypatch):
    cur = FakeCursor(rows=[])
    _fake_db(monkeypatch, cur)
    stamp = "2026-12-07T10:00:00+00:00"
    session_memory.list_sessions_for_user_org(7, 5, before=f"{stamp}|{SID}")
    sql, params = cur.executed[-1]
    assert "(s.updated_at, s.id) < (%s::timestamptz, %s::uuid)" in sql
    assert params == (7, session_memory.INCOGNITO_NAME, 5, stamp, SID, 20)


def test_listing_rows_carry_cursor(monkeypatch):
    stamp = datetime(2026, 12, 7, tzinfo=timezone.utc)
    cur = FakeCursor(rows=[(SID, 7, 5, "New Chat", stamp, stamp, 4, [5], "What is my VAT?")])
    _fake_db(monkeypatch, cur)
    rows = session_memory.list_sessions_for_user_org(7, 5)
    assert rows[0]["message_count"] == 4
    assert rows[0]["first_question"] == "What is my VAT?"
    assert rows[0]["cursor"] == f"{stamp.isoformat()}|{SID}"


# ── List endpoint ────────────────────────────────────────────────────────────

def test_list_endpoint_without_org_lists_all_threads_and_pages(client):
    rows = [_row(i) for i in range(1, 4)]
    with patch.object(session_memory, "list_sessions_for_user_org", return_value=rows) as listing:
        resp = client.get("/api/v1/sessions", params={"limit": 2}, headers=_bearer([5]))
    assert resp.status_code == 200
    body = resp.json()
    assert listing.call_args.args[1] is None
    assert listing.call_args.kwargs["limit"] == 3  # one extra row tells whether more exist
    assert [s["name"] for s in body["sessions"]] == ["Chat 1", "Chat 2"]
    assert body["has_more"] is True and body["next_cursor"] == rows[1]["cursor"]


def test_list_endpoint_last_page(client):
    rows = [_row(1)]
    with patch.object(session_memory, "list_sessions_for_user_org", return_value=rows) as listing:
        resp = client.get("/api/v1/sessions", params={"before": rows[0]["cursor"]}, headers=_bearer([5]))
    body = resp.json()
    assert listing.call_args.kwargs["before"] == rows[0]["cursor"]
    assert body["has_more"] is False and body["next_cursor"] is None


def test_list_endpoint_limit_is_capped(client):
    resp = client.get("/api/v1/sessions", params={"limit": 500}, headers=_bearer([5]))
    assert resp.status_code == 422


# ── Transcript paging ────────────────────────────────────────────────────────

def _msgs(n: int) -> List[Dict[str, Any]]:
    return [{"role": "user" if i % 2 == 0 else "assistant", "content": f"m{i}", "id": i + 1} for i in range(n)]


def test_transcript_has_more_drops_the_extra_oldest_message(client):
    with patch.object(session_memory, "get_session_record", return_value={"id": SID, "user_id": 7, "organization_id": 5, "organization_ids": [5]}), \
         patch.object(session_memory, "verify_session_ownership", return_value=True), \
         patch.object(session_memory, "get_transcript_by_session", return_value=_msgs(3)) as transcript:
        resp = client.get(f"/api/v1/sessions/{SID}/messages", params={"limit": 2, "before_id": 9}, headers=_bearer([5]))
    assert resp.status_code == 200
    body = resp.json()
    assert transcript.call_args.kwargs == {"limit": 3, "before_id": 9}
    assert [m["content"] for m in body["messages"]] == ["m1", "m2"]
    assert body["has_more"] is True


def test_transcript_sql_pages_by_id(monkeypatch):
    cur = FakeCursor(rows=[])
    _fake_db(monkeypatch, cur)
    session_memory.get_transcript_by_session(SID, limit=51, before_id=40)
    sql, params = cur.executed[-1]
    assert "AND id < %s" in sql
    assert params == (SID, 40, 51)


# ── Rename ───────────────────────────────────────────────────────────────────

def test_rename_sql_respects_user_choice(monkeypatch):
    cur = FakeCursor()
    conn = _fake_db(monkeypatch, cur)
    assert session_memory.rename_session(SID, 7, "  VAT for Q3  ", only_if_default=True) is True
    sql, params = cur.executed[-1]
    assert "name = 'New Chat'" in sql and "updated_at" not in sql  # a rename never reorders the list
    assert params == ("VAT for Q3", SID, 7)
    assert conn.committed


def test_rename_endpoint(client):
    rec = {"id": SID, "user_id": 7, "organization_id": 5, "organization_ids": [5], "name": "New Chat"}
    with patch.object(session_memory, "get_session_record", side_effect=[rec, {**rec, "name": "Q3 VAT"}]), \
         patch.object(session_memory, "rename_session", return_value=True) as rename:
        resp = client.patch(f"/api/v1/sessions/{SID}", json={"name": "Q3 VAT"}, headers=_bearer([5]))
    assert resp.status_code == 200
    assert resp.json()["name"] == "Q3 VAT"
    assert rename.call_args.kwargs == {"only_if_default": False}


def test_rename_someone_elses_thread_is_not_found(client):
    rec = {"id": SID, "user_id": 99, "organization_id": 5, "organization_ids": [5], "name": "x"}
    with patch.object(session_memory, "get_session_record", return_value=rec), \
         patch.object(session_memory, "rename_session") as rename:
        resp = client.patch(f"/api/v1/sessions/{SID}", json={"name": "mine"}, headers=_bearer([5]))
    assert resp.status_code == 404
    rename.assert_not_called()
