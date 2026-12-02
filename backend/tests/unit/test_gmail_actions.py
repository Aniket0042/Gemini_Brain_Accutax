"""Gmail actions the person confirms on a card (gmail/actions.py): draft or reply, organize, ZIP export, the confirm
and download routes. Google is faked; nothing leaves the machine."""
from __future__ import annotations

import base64
import email
import time
import zipfile
from unittest.mock import patch

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from gemini_brain import gmail
from gemini_brain.actions import pending
from gemini_brain.agent import tools as agent_tools
from gemini_brain.api import auth
from gemini_brain.api.app import app
from gemini_brain.config.settings import settings
from gemini_brain.gmail import actions, client, oauth, store
from gemini_brain.semantic.catalog import ToolInputError

REDIRECT = "http://localhost:3535/api/v1/gmail/callback"


@pytest.fixture
def on(tmp_path):
    with patch.multiple(settings, gmail_client_id="cid", gmail_client_secret="secret", gmail_redirect_uri=REDIRECT,
                        gmail_token_key=Fernet.generate_key().decode(), gmail_token_dir=str(tmp_path / "tok"),
                        gmail_actions_enabled=True, gmail_export_dir=str(tmp_path / "zip"),
                        pending_action_dir=str(tmp_path / "pending")):
        pending.reset_dir_cache()
        store.save(5, {"refresh_token": "rt", "access_token": "at", "expires_at": time.time() + 3600,
                       "scope": gmail.MODIFY_SCOPE})
        yield tmp_path
        pending.reset_dir_cache()


def ctx(**kw):
    return agent_tools.ToolContext(organization_ids=[1], subject="u", deadline=time.monotonic() + 30,
                                   user_id=5, session_id="s1", **kw)


def msg(mid, files=(), domain="dewa.gov.ae", date="2026-11-24T08:00:00+04:00"):
    return {"message_id": mid, "thread_id": "t" + mid, "from": {"name": "DEWA", "domain": domain}, "subject": "Bill",
            "date": date, "attachments": [{"number": i + 1, "attachment_id": f"a{i}", "filename": f,
                                           "mime_type": "application/pdf", "size_bytes": 1000}
                                          for i, f in enumerate(files)]}


# ---- scope ---------------------------------------------------------------------------------------------------------

def test_scope_follows_the_switch(on):
    assert gmail.requested_scope() == gmail.MODIFY_SCOPE
    with patch.object(settings, "gmail_actions_enabled", False):
        assert gmail.requested_scope() == gmail.READ_SCOPE
        assert not actions.offered(ctx())
    assert actions.offered(ctx())
    assert {"draft_email", "organize_mail", "export_mail_attachments"} <= {
        s["toolSpec"]["name"] for s in agent_tools.specs(ctx())}


def test_read_only_sign_in_cannot_draft(on):
    store.save(5, {"refresh_token": "rt", "scope": gmail.READ_SCOPE})
    with pytest.raises(ToolInputError, match="connect Gmail again"):
        actions.prepare_draft({"to": ["a@b.com"], "subject": "x", "body": "y"}, ctx())


# ---- draft ---------------------------------------------------------------------------------------------------------

def test_new_draft_makes_a_card_and_saves_only_on_confirm(on):
    c = ctx()
    with patch.object(client, "create_draft") as create:
        res = actions.prepare_draft({"to": ["ali@supplier.ae"], "subject": "Invoice 42", "body": "Please send it."}, c)
        create.assert_not_called()
    assert res["status"] == "draft_card_ready" and res["recipient_domains"] == ["supplier.ae"]
    assert c.cards[0]["type"] == "mail_action" and c.cards[0]["view"]["to"] == ["ali@supplier.ae"]
    with patch.object(client, "create_draft", return_value={"id": "d1"}) as create:
        done = actions.confirm(res["action_id"], user_id=5, organization_id=1)
        raw, thread = create.call_args[0][1], create.call_args[0][2]
    assert done.status == pending.DONE and done.result["draft_id"] == "d1" and thread is None
    m = email.message_from_bytes(raw)
    assert m["To"] == "ali@supplier.ae" and m["Subject"] == "Invoice 42" and "Please send it." in m.get_payload()
    with pytest.raises(pending.ActionStateError):  # a second click never saves a second draft
        actions.confirm(res["action_id"], user_id=5, organization_id=1)


def test_reply_uses_the_original_sender_and_thread(on):
    details = {"thread_id": "t9", "to": "billing@dewa.gov.ae", "subject": "Your bill",
               "message_id_header": "<m1@dewa>", "references": "<m0@dewa>"}
    with patch.object(client, "reply_details", return_value=details):
        res = actions.prepare_draft({"reply_to_message_id": "abc123", "body": "Received, thanks."}, ctx())
    assert res["reply"] is True and "billing@dewa.gov.ae" not in str(res)  # the model never sees the address
    with patch.object(client, "create_draft", return_value={"id": "d2"}) as create:
        actions.confirm(res["action_id"], user_id=5, organization_id=1)
    m = email.message_from_bytes(create.call_args[0][1])
    assert m["To"] == "billing@dewa.gov.ae" and m["Subject"] == "Re: Your bill"
    assert m["In-Reply-To"] == "<m1@dewa>" and m["References"] == "<m0@dewa> <m1@dewa>"
    assert create.call_args[0][2] == "t9"


@pytest.mark.parametrize("params,error", [
    ({"to": ["not an address"], "subject": "x", "body": "y"}, "not an email address"),
    ({"subject": "x", "body": "y"}, "to is empty"),
    ({"to": ["a@b.com"], "body": "y"}, "subject is empty"),
    ({"to": ["a@b.com"], "subject": "x", "body": " "}, "body is empty"),
])
def test_draft_checks(on, params, error):
    with pytest.raises(ToolInputError, match=error):
        actions.prepare_draft(params, ctx())


def test_there_is_no_send_call():
    assert not hasattr(client, "send") and "send" not in " ".join(dir(client)).lower().replace("sender", "")


# ---- organize ------------------------------------------------------------------------------------------------------

def test_organize_creates_missing_label_archives_and_marks_read(on):
    with patch.object(client, "search", return_value={"messages": [msg("m1"), msg("m2")]}):
        res = actions.prepare_organize({"query": "from:dewa.gov.ae", "add_labels": ["Bills/2026", "starred"],
                                        "archive": True, "mark_read": True}, ctx())
    assert res["emails"] == 2 and "Archive (take out of the inbox)" in res["changes"]
    with patch.object(client, "labels", return_value=[{"id": "L1", "name": "Other"}]), \
            patch.object(client, "create_label", return_value={"id": "L9"}) as create, \
            patch.object(client, "modify") as modify:
        done = actions.confirm(res["action_id"], user_id=5, organization_id=1)
    create.assert_called_once_with(5, "Bills/2026")
    ids, add, remove = modify.call_args[0][1:]
    assert ids == ["m1", "m2"] and add == ["L9", "STARRED"] and remove == ["INBOX", "UNREAD"]
    assert done.status == pending.DONE
    assert done.result["open_url"] == "https://mail.google.com/mail/u/0/#label/Bills%2F2026"


def test_unlabel_and_back_to_inbox_links_to_the_inbox(on):
    with patch.object(client, "search", return_value={"messages": [msg("m1")]}):
        res = actions.prepare_organize({"query": "label:bills-nov-2026", "remove_labels": ["Bills/Nov 2026"],
                                        "add_labels": ["inbox"]}, ctx())
    assert res["changes"] == ["Add label inbox", "Remove label Bills/Nov 2026"]
    with patch.object(client, "labels", return_value=[{"id": "L5", "name": "Bills/Nov 2026"}]), \
            patch.object(client, "create_label") as create, patch.object(client, "modify") as modify:
        done = actions.confirm(res["action_id"], user_id=5, organization_id=1)
    create.assert_not_called()
    assert modify.call_args[0][2:] == (["INBOX"], ["L5"])
    assert done.result["open_url"] == "https://mail.google.com/mail/u/0/#inbox"


def test_unlabel_only_links_to_the_same_search(on):
    with patch.object(client, "search", return_value={"messages": [msg("m1")]}):
        res = actions.prepare_organize({"query": "label:vendors-desert-line", "remove_labels": ["Vendors/Desert Line"]},
                                       ctx())
    with patch.object(client, "labels", return_value=[{"id": "L7", "name": "Vendors/Desert Line"}]), \
            patch.object(client, "modify"):
        done = actions.confirm(res["action_id"], user_id=5, organization_id=1)
    assert done.result["open_url"] == "https://mail.google.com/mail/u/0/#search/label%3Avendors-desert-line"


@pytest.mark.parametrize("params", [{"message_ids": ["m1"], "add_labels": ["TRASH"]},
                                    {"message_ids": ["m1"], "add_labels": ["spam"]},
                                    {"message_ids": ["m1"]},
                                    {"message_ids": ["m1"], "add_labels": ["X"], "remove_labels": ["x"]}])
def test_organize_refuses_trash_spam_and_empty(on, params):
    with patch.object(client, "message", return_value={**msg("m1"), "_body": ""}), pytest.raises(ToolInputError):
        actions.prepare_organize(params, ctx())


# ---- ZIP export ----------------------------------------------------------------------------------------------------

def test_export_builds_zip_on_confirm_and_downloads_once_done(on):
    found = {"messages": [msg("m1", ["INV 1.pdf", "logo.png"]), msg("m2", ["INV 1.pdf"], domain="du.ae")]}
    c = ctx()
    with patch.object(client, "search", return_value=found):
        res = actions.prepare_export({"query": "has:attachment", "extensions": ["PDF"]}, c)
    names = [f["name"] for f in c.cards[0]["view"]["files"]]
    assert names == ["2026-11-24_dewa.gov.ae_INV_1.pdf", "2026-11-24_du.ae_INV_1.pdf"] and res["files"] == 2

    app.dependency_overrides[auth.get_current_user] = lambda: auth.CurrentUser(user_id=5, email="u@x",
                                                                               allowed_org_ids=[1])
    try:
        api = TestClient(app)
        assert api.get(f"/api/v1/gmail/exports/{res['action_id']}").status_code == 404  # not built yet
        with patch.object(client, "attachment_bytes", return_value=b"%PDF-1.4 x"):
            r = api.post(f"/api/v1/actions/{res['action_id']}/confirm", json={})
        assert r.status_code == 200 and r.json()["block"]["status"] == "done"
        r = api.get(r.json()["block"]["result"]["download_path"])
        assert r.status_code == 200 and r.headers["content-type"] == "application/zip"
        z = zipfile.ZipFile(__import__("io").BytesIO(r.content))
        assert sorted(z.namelist()) == sorted(names) and z.read(names[0]) == b"%PDF-1.4 x"
    finally:
        app.dependency_overrides.clear()
    app.dependency_overrides[auth.get_current_user] = lambda: auth.CurrentUser(user_id=6, email="v@x",
                                                                               allowed_org_ids=[1])
    try:  # someone else's ZIP is "not found"
        assert TestClient(app).get(f"/api/v1/gmail/exports/{res['action_id']}").status_code == 404
    finally:
        app.dependency_overrides.clear()


def test_export_respects_the_size_cap_and_same_names(on):
    big = msg("m1", ["a.pdf", "a.pdf", "b.pdf"])
    big["attachments"][2]["size_bytes"] = 30 * 1024 * 1024
    with patch.object(client, "search", return_value={"messages": [big]}):
        res = actions.prepare_export({"query": "x"}, c := ctx())
    assert [f["name"] for f in c.cards[0]["view"]["files"]] == ["2026-11-24_dewa.gov.ae_a.pdf",
                                                                 "2026-11-24_dewa.gov.ae_a_2.pdf"]
    assert res["left_out"] == 1


def test_old_exports_are_swept(on):
    p = actions.export_path("act_" + "0" * 32)
    p.write_bytes(b"x")
    assert actions.sweep_exports(now=time.time() + actions.EXPORT_TTL_SECONDS + 5) == 1 and not p.exists()


def test_gmail_failure_on_draft_is_not_retried_blindly(on):
    with patch.object(client, "create_draft", side_effect=client.GmailApiError("Gmail answered 503.", 503)):
        res = actions.prepare_draft({"to": ["a@b.com"], "subject": "x", "body": "y"}, ctx())
        done = actions.confirm(res["action_id"], user_id=5, organization_id=1)
    assert done.status == pending.FAILED and "Check Gmail Drafts" in done.error["message"]


def test_a_second_card_of_the_same_kind_replaces_the_first(on):
    c = ctx()
    with patch.object(client, "search", return_value={"messages": [msg("m1", ["a.pdf"])]}):
        first = actions.prepare_export({"query": "has:attachment"}, c)
        second = actions.prepare_export({"query": "has:attachment newer_than:30d"}, c)
    assert len(c.cards) == 1 and c.cards[0]["action_id"] == second["action_id"]
    assert c.cards[0]["view"]["query"] == "has:attachment newer_than:30d"
    assert pending.get_for(first["action_id"], user_id=5).status == pending.DISCARDED


def test_the_zip_card_gets_no_cannot_export_note():
    from gemini_brain.artifacts import attach
    card = {"type": "mail_action", "view": {"kind": "export"}}
    out = attach.attach_delivery("Make a ZIP of all PDF invoices for last month", None, [card], status="ok")
    assert out == [card]
