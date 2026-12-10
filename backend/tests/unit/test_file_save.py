"""files_save_report: save a chat-made report to SharePoint / OneDrive or Google Drive after a card click.
The two upload modules and the stores are patched; the artifact store runs on a temp folder. No network."""
from __future__ import annotations

import time
from unittest.mock import patch

import pytest

from gemini_brain import gdrive, sharepoint
from gemini_brain.accutax_api.client import AccutaxCredential
from gemini_brain.actions import pending
from gemini_brain.agent import tools
from gemini_brain.artifacts import store as artifacts
from gemini_brain.config.settings import settings
from gemini_brain.files import actions_tool, save
from gemini_brain.gdrive import upload as gd_up
from gemini_brain.sharepoint import upload as sp_up


@pytest.fixture(autouse=True)
def env(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "artifact_dir", str(tmp_path / "art"))
    monkeypatch.setattr(settings, "pending_action_dir", str(tmp_path / "pending"))
    monkeypatch.setattr(settings, "agent_audit_log", str(tmp_path / "audit.jsonl"))
    monkeypatch.setattr(settings, "file_save_enabled", True)
    artifacts.reset_for_tests()
    pending.reset_dir_cache()
    yield
    artifacts.reset_for_tests()
    pending.reset_dir_cache()


def ctx(session="s1", user=501):
    return tools.ToolContext(organization_ids=[24], subject="t", deadline=time.monotonic() + 60, user_id=user,
                             session_id=session, accutax=AccutaxCredential("tok"))


def report(name="VAT_report.pdf", session="s1", user=501):
    return artifacts.put(b"%PDF-1.4 hello", filename=name, mime="application/pdf", user_id=user,
                         organization_id=24, session_id=session)


@pytest.fixture
def both():
    with patch.object(actions_tool, "_stores_for", return_value=["sharepoint", "gdrive"]), \
            patch.object(save, "_writable", return_value=True):
        yield


def test_scopes_follow_the_switch_and_a_write_sign_in_is_told_apart(monkeypatch):
    monkeypatch.setattr(settings, "file_save_enabled", False)
    assert "Files.ReadWrite.All" not in sharepoint.requested_scopes() and gdrive.requested_scope() == gdrive.READ_SCOPE
    monkeypatch.setattr(settings, "file_save_enabled", True)
    assert "Files.ReadWrite.All" in sharepoint.requested_scopes() and "Files.Read.All" not in sharepoint.requested_scopes()
    assert gdrive.SAVE_SCOPE in gdrive.requested_scope().split() and gdrive.READ_SCOPE in gdrive.requested_scope().split()
    assert sharepoint.can_read({"scope": "Files.ReadWrite.All Sites.Read.All"})
    assert sharepoint.can_write({"scope": "https://graph.microsoft.com/Files.ReadWrite.All"})
    assert not sharepoint.can_write({"scope": "Files.Read.All"})
    assert gdrive.can_write({"scope": f"{gdrive.READ_SCOPE} {gdrive.SAVE_SCOPE}"}) and not gdrive.can_write({"scope": gdrive.READ_SCOPE})


def test_the_tool_is_offered_only_with_the_switch_and_a_connected_store(monkeypatch):
    with patch.object(actions_tool, "_stores_for", return_value=["gdrive"]), patch.object(save, "_writable", return_value=True):
        assert "files_save_report" in [s["toolSpec"]["name"] for s in tools.specs(ctx())]
        monkeypatch.setattr(settings, "file_save_enabled", False)
        assert "files_save_report" not in [s["toolSpec"]["name"] for s in tools.specs(ctx())]
    monkeypatch.setattr(settings, "file_save_enabled", True)
    with patch.object(actions_tool, "_stores_for", return_value=[]):
        assert "files_save_report" not in [s["toolSpec"]["name"] for s in tools.specs(ctx())]


def test_a_read_only_connection_gets_a_reconnect_message_not_a_missing_tool(monkeypatch):
    report()
    with patch.object(actions_tool, "_stores_for", return_value=["gdrive"]), patch.object(save, "_writable", return_value=False):
        assert "files_save_report" in [s["toolSpec"]["name"] for s in tools.specs(ctx())]
        out, ok = tools.execute("files_save_report", {"store": "gdrive"}, ctx())
    assert not ok and "read access only" in out["error"] and "connect it again" in out["error"]


def test_a_card_is_made_for_the_newest_file_of_this_chat_and_nothing_is_uploaded(both):
    old = report("old.pdf")
    time.sleep(0.01)
    new = report("new.pdf")
    report("other_chat.pdf", session="s2")
    c = ctx()
    with patch.object(gd_up, "upload") as up:
        out, ok = tools.execute("files_save_report", {"store": "gdrive"}, c)
    assert ok and out["status"] == "save_card_ready" and out["file"] == "new.pdf" and old.id != new.id
    assert not up.called
    card = c.cards[0]
    assert card["type"] == "mail_action" and card["view"]["kind"] == "save" and card["view"]["folder"] == "Accutax AI Reports"


def test_no_file_yet_or_someone_elses_file_is_refused(both):
    out, ok = tools.execute("files_save_report", {"store": "gdrive"}, ctx())
    assert not ok and "No file was made" in out["error"]
    other = report(user=999)
    out, ok = tools.execute("files_save_report", {"store": "gdrive", "artifact_id": other.id}, ctx())
    assert not ok and "not found" in out["error"]
    out, ok = tools.execute("files_save_report", {"store": "box"}, ctx())
    assert not ok and "store must be" in out["error"]


def test_confirm_saves_to_google_drive_once(both):
    report()
    c = ctx()
    out, _ = tools.execute("files_save_report", {"store": "gdrive"}, c)
    with patch.object(gd_up, "ensure_folder", return_value={"id": "F1", "webViewLink": "https://drive/f"}), \
            patch.object(gd_up, "upload", return_value={"id": "X", "name": "VAT_report.pdf", "webViewLink": "https://drive/x"}) as up:
        done = save.confirm(out["action_id"], user_id=501, organization_id=24)
        assert done.status == "done" and done.result["open_url"] == "https://drive/x"
        args = up.call_args.args
        assert args[1] == "VAT_report.pdf" and args[2].startswith(b"%PDF") and args[4] == "F1"
        with pytest.raises(pending.ActionStateError):
            save.confirm(out["action_id"], user_id=501, organization_id=24)
        assert up.call_count == 1


def test_sharepoint_always_uses_the_report_folder_in_onedrive(both):
    report()
    out, ok = tools.execute("files_save_report", {"store": "sharepoint"}, ctx())
    assert ok and out["folder"] == "Accutax AI Reports"
    with patch.object(sp_up, "default_folder", return_value={"d": "D", "i": "R", "name": "Accutax AI Reports", "web": "https://sp/r"}), \
            patch.object(sp_up, "upload", return_value={"name": "VAT_report.pdf", "web_url": "https://sp/x"}) as up:
        done = save.confirm(out["action_id"], user_id=501, organization_id=24)
    assert done.status == "done" and up.call_args.args[1]["i"] == "R" and done.result["open_url"] == "https://sp/x"


def test_a_named_folder_is_not_used_and_the_card_says_so(both):
    report()
    for store in ("sharepoint", "gdrive"):
        out, ok = tools.execute("files_save_report", {"store": store, "folder_id": "sp_whatever"}, ctx())
        assert ok and out["folder"] == "Accutax AI Reports" and "always saved" in out["warnings"][0]


def test_store_spellings_are_accepted_and_a_lone_store_needs_no_answer(both):
    report()
    for word, label in (("Google Drive", "Google Drive"), ("gdrive", "Google Drive"), ("OneDrive", "SharePoint / OneDrive")):
        out, ok = tools.execute("files_save_report", {"store": word}, ctx())
        assert ok and out["where"] == label, word
    out, ok = tools.execute("files_save_report", {}, ctx())          # two stores connected, none named
    assert not ok and "Ask the person once" in out["error"]
    with patch.object(actions_tool, "_stores_for", return_value=["gdrive"]):
        out, ok = tools.execute("files_save_report", {}, ctx())
        assert ok and out["where"] == "Google Drive"
        spec = [s for s in tools.specs(ctx()) if s["toolSpec"]["name"] == "files_save_report"][0]
        assert spec["toolSpec"]["inputSchema"]["json"]["required"] == []


def test_a_vague_request_name_becomes_a_dated_file_name(both):
    rec = report("pdf-of-that.pdf")
    assert save.save_name(rec).startswith("Accutax_report_") and save.save_name(rec).endswith(".pdf")
    assert save.save_name(report("VAT_summary_Nov.pdf")) == "VAT_summary_Nov.pdf"
    out, _ = tools.execute("files_save_report", {"store": "gdrive"}, ctx())
    with patch.object(gd_up, "ensure_folder", return_value={"id": "F1"}), \
            patch.object(gd_up, "upload", return_value={"name": "x", "webViewLink": "l"}) as up:
        save.confirm(out["action_id"], user_id=501, organization_id=24)
    assert up.call_args.args[1].startswith("Accutax_report_") or up.call_args.args[1] == "VAT_summary_Nov.pdf"


def test_a_failed_upload_can_be_tried_again_and_says_nothing_was_saved(both):
    report()
    out, _ = tools.execute("files_save_report", {"store": "gdrive"}, ctx())
    err = gd_up.oauth.AuthError("Google Drive did not allow saving.")
    with patch.object(gd_up, "ensure_folder", side_effect=err):
        done = save.confirm(out["action_id"], user_id=501, organization_id=24)
    assert done.status == "pending" and "Nothing was saved" in done.error["message"]   # back to waiting: click again


def test_an_expired_file_fails_without_retry(both, monkeypatch):
    rec = report()
    out, _ = tools.execute("files_save_report", {"store": "gdrive"}, ctx())
    artifacts._records.pop(rec.id, None)
    from pathlib import Path
    Path(rec.path).unlink()
    done = save.confirm(out["action_id"], user_id=501, organization_id=24)
    assert done.status == "failed" and "expired" in done.error["message"]


def test_the_switch_off_stops_a_waiting_card(both, monkeypatch):
    report()
    out, _ = tools.execute("files_save_report", {"store": "gdrive"}, ctx())
    monkeypatch.setattr(settings, "file_save_enabled", False)
    done = save.confirm(out["action_id"], user_id=501, organization_id=24)
    assert done.status == "failed"


def test_asking_twice_replaces_the_first_card(both):
    report()
    c = ctx()
    first, _ = tools.execute("files_save_report", {"store": "gdrive"}, c)
    second, _ = tools.execute("files_save_report", {"store": "gdrive"}, c)
    assert len(c.cards) == 1 and pending.get_for(first["action_id"], user_id=501).status == pending.DISCARDED
