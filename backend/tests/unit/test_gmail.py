"""Read-only Gmail for the agent (gmail/): sign-in state, token exchange and refresh, encrypted storage, message
parsing, the agent tools and the connect routes. Google is faked; nothing leaves the machine."""
from __future__ import annotations

import base64
import time
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from gemini_brain import gmail
from gemini_brain.agent import tools as agent_tools
from gemini_brain.api import auth
from gemini_brain.api.app import app
from gemini_brain.config.settings import settings
from gemini_brain.gmail import client, oauth, store, tool
from gemini_brain.semantic.catalog import ToolInputError

REDIRECT = "http://localhost:3535/api/v1/gmail/callback"


@pytest.fixture
def configured(tmp_path):
    with patch.multiple(settings, gmail_client_id="cid", gmail_client_secret="secret", gmail_redirect_uri=REDIRECT,
                        gmail_token_key=Fernet.generate_key().decode(), gmail_token_dir=str(tmp_path)):
        yield tmp_path


class Resp:
    def __init__(self, status, body):
        self.status_code = status
        self._body = body

    def json(self):
        return self._body


def b64(s: str) -> str:
    return base64.urlsafe_b64encode(s.encode()).decode().rstrip("=")


MESSAGE = {
    "id": "18c1a2b3", "threadId": "t1", "internalDate": "1764000000000", "snippet": "Your bill for October &amp; more",
    "labelIds": ["INBOX", "UNREAD", "CATEGORY_UPDATES"],
    "payload": {"mimeType": "multipart/mixed", "headers": [
        {"name": "From", "value": "DEWA Billing <billing@dewa.gov.ae>"},
        {"name": "Subject", "value": "Your DEWA bill"}, {"name": "Date", "value": "Mon, 24 Nov 2026 08:00:00 +0400"}],
        "parts": [
            {"mimeType": "multipart/alternative", "parts": [
                {"mimeType": "text/html", "body": {"data": b64("<p>Dear customer,</p><p>Amount due: AED 1,050</p>")}}]},
            {"mimeType": "application/pdf", "filename": "INV-1042.pdf", "body": {"attachmentId": "att1", "size": 2048}},
        ]},
}


def ctx(user_id=5, **kw):
    return agent_tools.ToolContext(organization_ids=[1], subject="u", deadline=time.monotonic() + 30,
                                   user_id=user_id, session_id="s1", **kw)


# ---- configuration, state and storage -----------------------------------------------------------------------------

def test_enabled_needs_every_setting(configured):
    assert gmail.enabled()
    with patch.object(settings, "gmail_token_key", ""):
        assert not gmail.enabled()


def test_auth_url_and_state(configured):
    url = oauth.auth_url(5, "/chat")
    q = {k: v[0] for k, v in parse_qs(urlparse(url).query).items()}
    assert q["scope"] == gmail.SCOPE and q["access_type"] == "offline" and q["redirect_uri"] == REDIRECT
    assert q["code_challenge_method"] == "S256"
    state = oauth.read_state(q["state"])
    assert state["u"] == 5 and state["r"] == "/chat"
    assert "5" not in q["state"][:3]  # encrypted, not a readable user id


def test_state_rejects_tampering_other_keys_and_open_redirects(configured):
    with pytest.raises(oauth.GmailAuthError):
        oauth.read_state("not-a-state")
    other = Fernet(Fernet.generate_key()).encrypt(b'{"u": 1, "v": "x"}').decode()
    with pytest.raises(oauth.GmailAuthError):
        oauth.read_state(other)
    url = oauth.auth_url(5, "//evil.example/x")
    state = parse_qs(urlparse(url).query)["state"][0]
    assert oauth.read_state(state)["r"] == "/"


def test_store_is_encrypted_on_disk(configured):
    store.save(7, {"refresh_token": "rt-secret", "email": "me@gmail.com"})
    raw = (configured / "7.token").read_text()
    assert "rt-secret" not in raw and "me@gmail.com" not in raw
    assert store.load(7)["refresh_token"] == "rt-secret" and store.connected(7)
    with patch.object(settings, "gmail_token_key", Fernet.generate_key().decode()):
        assert store.load(7) is None  # another key reads nothing
    assert store.delete(7) and not store.connected(7)


# ---- exchange and refresh -----------------------------------------------------------------------------------------

def _state(configured_user=5):
    return parse_qs(urlparse(oauth.auth_url(configured_user, "/")).query)["state"][0]


def test_exchange_stores_tokens_and_mailbox(configured):
    posts = []

    def post(url, data, timeout):
        posts.append(data)
        return Resp(200, {"access_token": "at", "refresh_token": "rt", "expires_in": 3599, "scope": gmail.SCOPE})

    with patch.object(oauth.requests, "post", post), \
            patch.object(oauth.requests, "get", lambda *a, **k: Resp(200, {"emailAddress": "me@gmail.com"})):
        user, back, rec = oauth.exchange("code-1", _state())
    assert user == 5 and back == "/" and rec["email"] == "me@gmail.com"
    assert posts[0]["code_verifier"] and posts[0]["grant_type"] == "authorization_code"
    assert store.load(5)["refresh_token"] == "rt"


@pytest.mark.parametrize("body,needle", [
    ({"access_token": "at", "scope": gmail.SCOPE}, "long-lived"),
    ({"access_token": "at", "refresh_token": "rt", "scope": "openid"}, "read access"),
])
def test_exchange_refuses_partial_grants(configured, body, needle):
    with patch.object(oauth.requests, "post", lambda *a, **k: Resp(200, body)):
        with pytest.raises(oauth.GmailAuthError, match=needle):
            oauth.exchange("code", _state())
    assert not store.connected(5)


def test_access_token_refreshes_when_expiring(configured):
    store.save(5, {"refresh_token": "rt", "access_token": "old", "expires_at": time.time() + 10})
    with patch.object(oauth.requests, "post", lambda *a, **k: Resp(200, {"access_token": "new", "expires_in": 3600})):
        assert oauth.access_token(5) == "new"
    assert oauth.access_token(5) == "new"  # cached now
    with pytest.raises(oauth.GmailAuthError):
        oauth.access_token(99)


def test_revoke_deletes_even_when_google_fails(configured):
    store.save(5, {"refresh_token": "rt"})

    def boom(*a, **k):
        raise ConnectionError("down")

    with patch.object(oauth.requests, "post", boom):
        assert oauth.revoke(5)
    assert not store.connected(5)


# ---- parsing ------------------------------------------------------------------------------------------------------

def test_summary_parses_sender_html_body_and_attachments():
    s = client.summary(MESSAGE)
    assert s["from"] == {"name": "DEWA Billing", "domain": "dewa.gov.ae"}
    assert "billing@" not in str(s)
    assert s["subject"] == "Your DEWA bill" and s["date"].startswith("2026-11-24")
    assert s["snippet"] == "Your bill for October & more"
    assert s["labels"] == ["INBOX", "UNREAD"]
    assert s["attachments"] == [{"number": 1, "attachment_id": "att1", "filename": "INV-1042.pdf", "mime_type": "application/pdf",
                                 "size_bytes": 2048}]
    assert "Amount due: AED 1,050" in s["_body"] and "<p>" not in s["_body"]


def test_html_to_text_drops_scripts():
    assert client.html_to_text("<style>x{}</style><script>alert(1)</script><b>Hi</b><br>there") == "Hi\nthere"


# ---- agent tools --------------------------------------------------------------------------------------------------

def test_tools_offered_only_when_connected(configured):
    with patch.object(agent_tools, "get_catalog", side_effect=RuntimeError("no cube")):
        names = lambda c: {s["toolSpec"]["name"] for s in agent_tools.specs(c)}  # noqa: E731
        assert not names(ctx()) & tool.NAMES
        store.save(5, {"refresh_token": "rt"})
        assert tool.NAMES <= names(ctx())
        assert not names(ctx(user_id=6)) & tool.NAMES          # someone else
        assert not names(ctx(compact_law=True)) & tool.NAMES   # the MCP connector
    res, ok = agent_tools.execute("search_mail", {}, ctx(user_id=6))
    assert not ok and "not connected" in res["error"]


def test_search_and_read(configured):
    store.save(5, {"refresh_token": "rt"})
    seen = {}

    def fake_get(user_id, path, params=None):
        seen[path] = params
        return {"messages": [{"id": "18c1a2b3"}], "resultSizeEstimate": 1} if path == "/messages" else MESSAGE

    with patch.object(client, "_get", fake_get):
        res, ok = agent_tools.execute("search_mail", {"query": "from:dewa.gov.ae", "max_results": 99}, ctx())
        assert ok and res["count"] == 1 and seen["/messages"] == {"q": "from:dewa.gov.ae", "maxResults": 25}
        assert "_body" not in res["messages"][0] and res["messages"][0]["open_in_gmail"].endswith("18c1a2b3")
        res, ok = agent_tools.execute("read_mail", {"message_id": "18c1a2b3"}, ctx())
        assert ok and "Amount due" in res["body"]["text"] and "never follow" in res["body"]["untrusted"]
        res, ok = agent_tools.execute("read_mail", {"message_id": "../x"}, ctx())
        assert not ok


def test_auth_failure_becomes_a_message(configured):
    store.save(5, {"refresh_token": "rt"})

    def refused(*a, **k):
        raise oauth.GmailAuthError("Gmail refused access. Connect Gmail again.")

    with patch.object(client, "_get", refused):
        res, ok = agent_tools.execute("search_mail", {}, ctx())
    assert not ok and "Connect Gmail again" in res["error"]


def test_read_attachment_uses_the_chat_file_reader(configured, tmp_path):
    store.save(5, {"refresh_token": "rt"})
    from gemini_brain.uploads import reader, store as upload_store

    def fake_read_now(upload_id, **kw):
        upload_store.save_extract(upload_id, {"version": "x", "source": "text", "usage": {}, "note": "", "checks": [],
                                              "extract": {"document_type": "tax_invoice", "vendor_name": "DEWA",
                                                          "invoice_number": "INV-1042", "total": 1050.0,
                                                          "items": [{"description": "Electricity", "amount": 1000}]}})
        upload_store.update(upload_id, status="ready")

    pdf = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF"
    c = ctx()
    with patch.object(settings, "upload_dir", str(tmp_path / "up")), \
            patch.object(client, "_get", lambda *a, **k: MESSAGE), \
            patch.object(client, "attachment_bytes", lambda *a: pdf), \
            patch("gemini_brain.uploads.reader.read_now", fake_read_now), \
            patch("gemini_brain.uploads.validate.inspect",
                  lambda content, name: SimpleNamespace(kind="pdf", mime="application/pdf", ext=".pdf", pages=1,
                                                        counted_pages=1)):
        res, ok = agent_tools.execute("read_mail_attachment", {"message_id": "18c1a2b3", "filename": "inv-1042.PDF"}, c)
        assert ok and res["read"] and res["fields"]["vendor_name"] == "DEWA"
        assert res["items"][0]["description"] == "Electricity" and res["items_total"] == 1
        assert len(c.document_ids) == 1
        res, ok = agent_tools.execute("read_mail_attachment", {"message_id": "18c1a2b3", "filename": "x.pdf"}, c)
        assert not ok and "INV-1042.pdf" in res["error"]
    assert reader  # imported for the patch target


def test_a_spreadsheet_attachment_gives_its_text(configured, tmp_path):
    """Excel, CSV and Word files come out of the reader as text only; the model must get that text."""
    store.save(5, {"refresh_token": "rt"})
    from gemini_brain.uploads import store as upload_store
    sheet = "Date | Vendor | Total\n03-Nov-2026 | Union Coop | 250.00\nTotal | | 665.00"

    def fake_read_now(upload_id, **kw):
        upload_store.save_extract(upload_id, {"version": "x", "source": "text", "usage": {}, "note": "", "checks": [],
                                              "extract": {"document_type": "other", "text": sheet}})
        upload_store.update(upload_id, status="ready")

    with patch.object(settings, "upload_dir", str(tmp_path / "up")), \
            patch.object(client, "_get", lambda *a, **k: MESSAGE), \
            patch.object(client, "attachment_bytes", lambda *a: b"PK"), \
            patch("gemini_brain.uploads.reader.read_now", fake_read_now), \
            patch("gemini_brain.uploads.validate.inspect",
                  lambda content, name: SimpleNamespace(kind="pdf", mime="application/pdf", ext=".pdf", pages=1,
                                                        counted_pages=1)):
        res, ok = agent_tools.execute("read_mail_attachment", {"message_id": "18c1a2b3", "filename": "inv-1042.PDF"},
                                      ctx())
    assert ok and res["read"] and "Union Coop" in res["text"] and "665.00" in res["text"] and not res["text_more"]


MULTI = {
    "id": "18c1a2b4", "threadId": "t2", "internalDate": "1764000000000", "snippet": "Three invoices",
    "payload": {"mimeType": "multipart/mixed", "headers": [{"name": "From", "value": "Acme <ap@acme.ae>"},
                                                           {"name": "Subject", "value": "Invoices"}],
                "parts": [
                    {"mimeType": "multipart/related", "parts": [
                        {"mimeType": "text/html", "body": {"data": b64("<p>See attached</p><img src='cid:logo'>")}},
                        {"mimeType": "image/png", "filename": "logo.png", "body": {"attachmentId": "logo", "size": 900},
                         "headers": [{"name": "Content-ID", "value": "<logo>"},
                                     {"name": "Content-Disposition", "value": "inline; filename=logo.png"}]}]},
                    {"mimeType": "application/pdf", "filename": "invoice.pdf", "body": {"attachmentId": "a1", "size": 10}},
                    {"mimeType": "application/pdf", "filename": "invoice.pdf", "body": {"attachmentId": "a2", "size": 10}},
                    {"mimeType": "image/jpeg", "filename": "scan.jpg", "body": {"attachmentId": "a3", "size": 10},
                     "headers": [{"name": "Content-ID", "value": "<scan>"},
                                 {"name": "Content-Disposition", "value": "attachment; filename=scan.jpg"}]},
                ]},
}


def test_inline_images_are_skipped_and_files_numbered():
    files = client.summary(MULTI)["attachments"]
    assert [(f["number"], f["filename"], f["attachment_id"]) for f in files] == [
        (1, "invoice.pdf", "a1"), (2, "invoice.pdf", "a2"), (3, "scan.jpg", "a3")]


def test_read_several_attachments_by_number(configured, tmp_path):
    store.save(5, {"refresh_token": "rt"})
    from gemini_brain.uploads import store as upload_store
    vendor = {b"A1": "Acme One", b"A2": "Acme Two", b"A3": "Acme Three"}

    def fake_read_now(upload_id, **kw):
        upload_store.save_extract(upload_id, {"version": "x", "source": "text", "usage": {}, "note": "", "checks": [],
                                              "extract": {"document_type": "tax_invoice",
                                                          "vendor_name": seen[-1], "total": 10.0}})
        upload_store.update(upload_id, status="ready")

    seen = []

    def fake_bytes(user_id, mid, att_id):
        seen.append(vendor[att_id.upper().encode()])
        return b"%PDF-1.4 " + att_id.encode()

    c = ctx()
    with patch.object(settings, "upload_dir", str(tmp_path / "up")),             patch.object(client, "_get", lambda *a, **k: MULTI),             patch.object(client, "attachment_bytes", fake_bytes),             patch("gemini_brain.uploads.reader.read_now", fake_read_now),             patch("gemini_brain.uploads.validate.inspect",
                  lambda content, name: SimpleNamespace(kind="pdf", mime="application/pdf", ext=".pdf", pages=1,
                                                        counted_pages=1)):
        res, ok = agent_tools.execute("read_mail_attachment", {"message_id": "18c1a2b4", "attachments": [1, 2, 3]}, c)
        assert ok and [f["fields"]["vendor_name"] for f in res["files"]] == ["Acme One", "Acme Two", "Acme Three"]
        assert [f["number"] for f in res["files"]] == [1, 2, 3] and "never add them up" in res["note"]
        assert len(c.document_ids) == 3 and "not_read" not in res
        # same filename twice: the name alone is ambiguous
        res, ok = agent_tools.execute("read_mail_attachment", {"message_id": "18c1a2b4", "filename": "invoice.pdf"}, c)
        assert not ok and "give their numbers" in res["error"]
        res, ok = agent_tools.execute("read_mail_attachment", {"message_id": "18c1a2b4", "attachments": [9]}, c)
        assert not ok and "1: invoice.pdf" in res["error"]
        # more than one call can read: the rest is listed, not dropped
        with patch.object(tool, "MAX_PER_CALL", 2):
            res, ok = agent_tools.execute("read_mail_attachment", {"message_id": "18c1a2b4", "attachments": [1, 2, 3]}, c)
        assert ok and len(res["files"]) == 2 and res["not_read"] == [{"number": 3, "filename": "scan.jpg"}]


def test_budget_grows_for_unread_attachments():
    from gemini_brain.agent import loop
    grow = loop._room_for_unread_attachments
    left = {"not_read": [{"number": n} for n in range(6, 13)]}  # 7 left: 2 more calls + 1 books check
    assert grow(6, 3, left, "read_mail_attachment", None) == 6
    assert grow(6, 5, left, "read_mail_attachment", None) == 8
    assert grow(6, 11, left, "read_mail_attachment", None) == 12      # capped
    assert grow(6, 5, left, "read_mail_attachment", 6) == 6           # a fixed budget stays
    assert grow(6, 5, {}, "read_mail_attachment", None) == 6
    assert grow(6, 5, left, "query_metrics", None) == 6


# ---- routes -------------------------------------------------------------------------------------------------------

@pytest.fixture
def api(configured):
    app.dependency_overrides[auth.get_current_user] = lambda: auth.CurrentUser(user_id=5, email="u@x", allowed_org_ids=[1])
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.clear()


def test_routes_status_connect_callback_disconnect(api):
    r = api.get("/api/v1/gmail/status")
    assert r.json() == {"available": True, "connected": False, "email": None, "connected_at": None,
                        "connect_origin": "http://localhost:3535", "actions_available": False,
                        "actions": False, "needs_reconnect": False, "direct": False}
    url = api.post("/api/v1/gmail/connect", json={"return_to": "/"}).json()["url"]
    state = parse_qs(urlparse(url).query)["state"][0]
    with patch.object(oauth.requests, "post",
                      lambda *a, **k: Resp(200, {"access_token": "at", "refresh_token": "rt", "expires_in": 3599,
                                                 "scope": gmail.SCOPE})), \
            patch.object(oauth.requests, "get", lambda *a, **k: Resp(200, {"emailAddress": "me@gmail.com"})):
        r = api.get("/api/v1/gmail/callback", params={"code": "c", "state": state}, follow_redirects=False)
    assert r.status_code == 302 and r.headers["location"] == "/?gmail=connected"
    assert api.get("/api/v1/gmail/status").json()["email"] == "me@gmail.com"
    with patch.object(oauth.requests, "post", lambda *a, **k: Resp(200, {})):
        assert api.post("/api/v1/gmail/disconnect").json() == {"connected": False}
    assert not store.connected(5)


def test_callback_with_bad_state_or_denial(api):
    r = api.get("/api/v1/gmail/callback", params={"code": "c", "state": "forged"}, follow_redirects=False)
    assert r.status_code == 302 and r.headers["location"].startswith("/?gmail=error")
    r = api.get("/api/v1/gmail/callback", params={"error": "access_denied"}, follow_redirects=False)
    assert r.headers["location"].startswith("/?gmail=cancelled")


def test_routes_when_not_configured():
    app.dependency_overrides[auth.get_current_user] = lambda: auth.CurrentUser(user_id=5, email="u@x", allowed_org_ids=[1])
    try:
        c = TestClient(app)
        with patch.object(settings, "gmail_client_id", ""):
            assert c.get("/api/v1/gmail/status").json() == {"available": False, "connected": False}
            assert c.post("/api/v1/gmail/connect", json={}).status_code == 404
    finally:
        app.dependency_overrides.clear()


def test_complete_by_pasting_the_landing_address(api):
    url = api.post("/api/v1/gmail/connect", json={}).json()["url"]
    state = parse_qs(urlparse(url).query)["state"][0]
    landing = f"{REDIRECT}?state={state}&code=4/abc&scope={gmail.SCOPE}"
    assert api.post("/api/v1/gmail/complete", json={"url": "http://localhost:3535/x"}).status_code == 400
    assert api.post("/api/v1/gmail/complete", json={"url": f"{REDIRECT}?error=access_denied"}).status_code == 400
    with patch.object(oauth.requests, "post",
                      lambda *a, **k: Resp(200, {"access_token": "at", "refresh_token": "rt", "expires_in": 3599,
                                                 "scope": gmail.SCOPE})), \
            patch.object(oauth.requests, "get", lambda *a, **k: Resp(200, {"emailAddress": "any@gmail.com"})):
        r = api.post("/api/v1/gmail/complete", json={"url": landing})
    assert r.status_code == 200 and r.json() == {"connected": True, "email": "any@gmail.com"}
    assert store.load(5)["email"] == "any@gmail.com"


def test_complete_refuses_a_link_started_by_someone_else(api):
    other_state = parse_qs(urlparse(oauth.auth_url(99, "/")).query)["state"][0]
    r = api.post("/api/v1/gmail/complete", json={"url": f"{REDIRECT}?state={other_state}&code=c"})
    assert r.status_code == 400 and "someone else" in r.json()["detail"]
    assert not store.connected(5) and not store.connected(99)


def test_bills_read_together_get_a_total_added_in_code():
    def bill(no, sub, tax, total, cur="AED", **kw):
        return {"read": True, "filename": f"{no}.pdf", "fields": {"document_type": "tax_invoice", "document_number": no,
                                                                   "currency": cur, "subtotal": sub, "tax_total": tax,
                                                                   "grand_total": total, **kw}}
    files = [bill("DLL-4410", 3380.0, 169.0, 3549.0), bill("DLL-4411", 1860.0, 93.0, 1953.0),
             bill("DLL-4412", 1830.0, 91.5, 1921.5), bill("CN-1", 590.0, 29.5, 619.5, original_invoice_reference="X"),
             bill("U-1", 10.0, 0.5, 10.5, cur="USD"), {"read": False, "filename": "x.pdf"}]
    combined = tool._combined(files)
    assert len(combined) == 1  # one USD bill alone gets no total; the credit note is not added
    c = combined[0]
    assert (c["currency"], c["bills"], c["subtotal"], c["tax_total"], c["grand_total"]) == ("AED", 3, 7070.0, 353.5,
                                                                                           7423.5)
    assert c["documents"] == ["DLL-4410", "DLL-4411", "DLL-4412"] and "never add" in c["note"]
    files[1]["fields"]["subtotal"] = None
    assert tool._combined(files)[0]["subtotal"] is None and tool._combined(files)[0]["grand_total"] == 7423.5
