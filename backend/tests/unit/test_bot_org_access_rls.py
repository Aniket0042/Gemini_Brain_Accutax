"""Bots check their owner's access with no signed-in request, so the check reads public.organizations and
public.collaborators itself. Both have row-level security keyed on app.current_org. A fake connection stands in for
Postgres and applies the same rule."""
from gemini_brain.api import auth
from gemini_brain.config.settings import settings

OWNED = {6: 26, 7: 99, 9: 26}  # company -> owner


class FakeConn:
    def __init__(self, fail_on=None):
        self.current, self.log, self.sql, self.fail_on = None, [], "", fail_on
        self.autocommit, self.closed, self.result = True, False, []

    def cursor(self):
        return self

    def execute(self, sql, params=None):
        if sql.startswith("SET LOCAL app.current_org"):
            assert self.autocommit is False  # SET LOCAL does nothing outside a transaction
            self.current = int(params[0])
            self.log.append(self.current)
            return
        if self.current == self.fail_on:
            raise RuntimeError("down")
        self.sql = sql
        visible = {self.current} & set(OWNED)
        self.result = [(o,) for o in visible if OWNED[o] == params["uid"] and o == params["oid"]]

    def fetchall(self):
        return self.result

    def commit(self):
        self.current = None

    rollback = commit

    def close(self):
        self.closed = True


def _check(monkeypatch, conn, orgs, mode="gateway"):
    monkeypatch.setattr(settings, "ai_auth_mode", mode)
    monkeypatch.setattr(auth, "get_connection", lambda db_name="": conn)
    return auth.check_user_org_access(26, orgs)


def test_owner_is_found_under_row_level_security(monkeypatch):
    conn = FakeConn()
    assert _check(monkeypatch, conn, [6]) == [6]
    assert conn.autocommit is True and conn.closed


def test_companies_of_others_are_refused(monkeypatch):
    conn = FakeConn()
    assert _check(monkeypatch, conn, [9, 7, 6, 6]) == [6, 9]
    assert conn.log == [6, 7, 9]  # one at a time, each once
    assert _check(monkeypatch, FakeConn(), [7]) == []


def test_only_the_asked_companies_are_returned(monkeypatch):
    assert _check(monkeypatch, FakeConn(), [6]) == [6]  # 9 is owned too, but the bot does not cover it


def test_a_failure_is_not_a_lost_permission(monkeypatch):
    conn = FakeConn(fail_on=9)
    assert _check(monkeypatch, conn, [6, 9]) is None  # never a partial answer, which would drop company 9
    assert conn.autocommit is True and conn.closed


def test_local_test_grants_do_not_count_behind_the_gateway(monkeypatch):
    conn = FakeConn()
    _check(monkeypatch, conn, [6])
    assert "public.collaborators" in conn.sql and "user_organizations" not in conn.sql
    _check(monkeypatch, conn, [6], mode="legacy")
    assert "public.user_organizations" in conn.sql
