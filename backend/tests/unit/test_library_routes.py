"""The library page groups each report's files, lists attached files and bot findings, and keeps pins per person."""
import time

import pytest

from gemini_brain.api import library_routes as lib


class Rec:
    def __init__(self, id, fmt, session="s1", created=None, purged=False, path=__file__):
        self.id, self.fmt, self.session_id = id, fmt, session
        self.filename = f"report.{fmt}"
        self.size_bytes = 10
        self.organization_id = 24
        self.created_at = created or time.time()
        self.purged_at = time.time() if purged else None
        self.expires_at = time.time() + 3600
        self.path = path
        self.regenerated_from = None


@pytest.fixture
def tmp_prefs(monkeypatch, tmp_path):
    monkeypatch.setattr(lib, "_prefs_path", lambda uid: tmp_path / f"{uid}.json")


def test_formats_of_one_report_are_one_item(monkeypatch, tmp_prefs):
    from gemini_brain.artifacts import store
    spec = {"title": "Quarterly Profit and Loss", "generated_at": "g1", "insight": "Revenue fell. More text.", "tables": [{}]}
    monkeypatch.setattr(store, "list_for_user", lambda uid: [(Rec("a", "pdf"), spec), (Rec("b", "csv"), spec),
                                                            (Rec("c", "pdf", session="s2", purged=True), {"title": "Old", "generated_at": "g0"})])
    monkeypatch.setattr(lib, "_uploads", lambda uid: [])
    monkeypatch.setattr(lib, "_bots", lambda uid: [])
    body = lib.build(1)
    reports = {i["title"]: i for i in body["items"]}
    assert [f["format"] for f in reports["Quarterly Profit and Loss"]["files"]] == ["pdf", "csv"]
    assert reports["Quarterly Profit and Loss"]["summary"] == "Revenue fell."
    assert reports["Old"]["status"] == "expired" and reports["Old"]["files"][0]["regenerable"]
    assert body["counts"]["all"] == 2 and body["counts"]["ai"] == 2


def test_pin_and_archive_change_counts(monkeypatch, tmp_prefs):
    monkeypatch.setattr(lib, "_reports", lambda uid: [])
    monkeypatch.setattr(lib, "_uploads", lambda uid: [{"key": "file:x", "type": "file", "source": "me", "status": "needs_review", "created_at": "2026-12-01"}])
    monkeypatch.setattr(lib, "_bots", lambda uid: [{"key": "finding:b:k", "type": "finding", "source": "ai", "status": "needs_decision", "created_at": "2026-12-02"}])

    class U:
        user_id = 7
    lib.set_prefs(lib.PrefsBody(key="file:x", archived=True), U())
    lib.set_prefs(lib.PrefsBody(key="finding:b:k", pinned=True), U())
    body = lib.build(7)
    items = {i["key"]: i for i in body["items"]}
    assert items["finding:b:k"]["pinned"] and items["file:x"]["archived"]
    assert body["counts"] == {"all": 1, "ai": 1, "me": 0, "needs_you": 1, "archived": 1}
    lib.set_prefs(lib.PrefsBody(key="file:x", archived=False), U())
    assert lib.build(7)["counts"]["archived"] == 0


def test_one_failing_source_keeps_the_rest(monkeypatch, tmp_prefs):
    monkeypatch.setattr(lib, "_reports", lambda uid: [])
    monkeypatch.setattr(lib, "_uploads", lambda uid: [{"key": "file:x", "type": "file", "source": "me", "status": "ready", "created_at": "x"}])
    def boom(uid): raise RuntimeError("db down")
    monkeypatch.setattr(lib, "_bots", boom)
    body = lib.build(1)
    assert body["errors"] == ["bots"] and len(body["items"]) == 1


def test_rename_and_delete_report(monkeypatch, tmp_prefs, tmp_path):
    from gemini_brain.artifacts import store
    spec = {"title": "Quarterly P&L", "generated_at": "g1"}
    deleted = []
    monkeypatch.setattr(store, "list_for_user", lambda uid: [(Rec("a", "pdf"), spec), (Rec("b", "csv"), spec)])
    monkeypatch.setattr(store, "delete_for_user", lambda ids, uid: deleted.extend(ids) or len(ids))
    monkeypatch.setattr(lib, "_uploads", lambda uid: [])
    monkeypatch.setattr(lib, "_bots", lambda uid: [])

    class U:
        user_id = 3
    lib.set_prefs(lib.PrefsBody(key="report:a", title="  Board   pack Q4 "), U())
    item = lib.build(3)["items"][0]
    assert item["title"] == "Board pack Q4" and item["original_title"] == "Quarterly P&L"
    lib.set_prefs(lib.PrefsBody(key="report:a", title=""), U())
    assert lib.build(3)["items"][0]["title"] == "Quarterly P&L"
    assert lib.delete_item("report:a", U()) == {"key": "report:a", "deleted": 2}
    assert sorted(deleted) == ["a", "b"]
    with pytest.raises(Exception):
        lib.delete_item("finding:b:k", U())


def test_delete_for_user_skips_other_people(tmp_path, monkeypatch):
    from gemini_brain.artifacts import store
    monkeypatch.setattr(store, "_root", tmp_path)
    store.reset_for_tests()
    mine = store.put(b"x", filename="a.pdf", mime="application/pdf", user_id=1, spec={"title": "t"})
    theirs = store.put(b"y", filename="b.pdf", mime="application/pdf", user_id=2)
    assert store.delete_for_user([mine.id, theirs.id], 1) == 1
    assert store.get(mine.id) is None and store.get_spec(mine.id) is None
    assert store.get(theirs.id) is not None
