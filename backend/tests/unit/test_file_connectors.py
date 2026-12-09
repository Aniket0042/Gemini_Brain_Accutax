"""File connectors (files/, sharepoint/, gdrive/): switches and scopes, short file ids, search and folder queries, reading
files through the shared reader, the agent wiring and the routes. Microsoft Graph and the Drive API are faked; nothing
leaves the machine."""
from __future__ import annotations

import datetime as dt
import json
import time
from unittest.mock import MagicMock, patch
from urllib.parse import parse_qs, urlparse

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from gemini_brain import gdrive, sharepoint
from gemini_brain.agent import tools as agent_tools
from gemini_brain.api import auth
from gemini_brain.api.app import app
from gemini_brain.config.settings import settings
from gemini_brain.files import kind_of, reading
from gemini_brain.files.idmap import MAX_ENTRIES
from gemini_brain.gdrive import client as drive_client
from gemini_brain.gdrive import oauth as drive_oauth
from gemini_brain.gdrive import store as drive_store
from gemini_brain.gdrive import tool as drive_tool
from gemini_brain.gmail import tool as gmail_tool
from gemini_brain.semantic.catalog import ToolInputError
from gemini_brain.sharepoint import client as sp_client
from gemini_brain.sharepoint import oauth as sp_oauth
from gemini_brain.sharepoint import store as sp_store
from gemini_brain.sharepoint import tool as sp_tool

OUTLOOK_REDIRECT = "https://assistant.example.com/api/v1/outlook/callback"
GMAIL_REDIRECT = "https://assistant.example.com/api/v1/gmail/callback"


@pytest.fixture
def on(tmp_path):
    key = Fernet.generate_key().decode()
    with patch.multiple(settings, sharepoint_enabled=True, gdrive_enabled=True,
                        outlook_client_id="cid", outlook_client_secret="secret", outlook_redirect_uri=OUTLOOK_REDIRECT,
                        outlook_token_key=key, outlook_token_dir=str(tmp_path / "outlook"), outlook_tenant="common",
                        gmail_client_id="gid", gmail_client_secret="gsecret", gmail_redirect_uri=GMAIL_REDIRECT,
                        gmail_token_key=key, gmail_token_dir=str(tmp_path / "gmail"),
                        sharepoint_redirect_uri="", sharepoint_token_dir="", gdrive_redirect_uri="",
                        gdrive_token_dir=""):
        sp_store.save(5, {"refresh_token": "rt", "access_token": "at", "expires_at": time.time() + 3600,
                          "scope": "offline_access openid User.Read Files.Read.All Sites.Read.All"})
        drive_store.save(5, {"refresh_token": "rt", "access_token": "at", "expires_at": time.time() + 3600,
                             "scope": gdrive.READ_SCOPE})
        yield tmp_path


def ctx(**kw):
    return agent_tools.ToolContext(organization_ids=[1], subject="u", deadline=time.monotonic() + 30,
                                   user_id=5, session_id="s1", **kw)


# ---- switches, defaults and scopes ---------------------------------------------------------------------------------

def test_both_connectors_are_off_until_switched_on(on):
    assert sharepoint.enabled() and gdrive.enabled()
    with patch.object(settings, "sharepoint_enabled", False):
        assert not sharepoint.enabled() and not sp_tool.offered(ctx())
    with patch.object(settings, "gdrive_enabled", False):
        assert not gdrive.enabled() and not drive_tool.offered(ctx())
    with patch.object(settings, "outlook_client_secret", ""):
        assert not sharepoint.enabled()
    with patch.object(settings, "gmail_token_key", ""):
        assert not gdrive.enabled()


def test_settings_are_taken_from_the_mail_connectors(on):
    assert sharepoint.redirect_uri() == "https://assistant.example.com/api/v1/sharepoint/callback"
    assert gdrive.redirect_uri() == "https://assistant.example.com/api/v1/gdrive/callback"
    assert sharepoint.token_dir().endswith("sharepoint") and gdrive.token_dir().endswith("gdrive")
    with patch.object(settings, "sharepoint_redirect_uri", "https://other/cb"):
        assert sharepoint.redirect_uri() == "https://other/cb"
    with patch.object(settings, "outlook_redirect_uri", "https://x/odd/path"):
        assert sharepoint.redirect_uri() == "" and not sharepoint.enabled()


def test_sharepoint_asks_for_read_scopes_only_and_for_work_accounts(on):
    scopes = " ".join(sharepoint.requested_scopes())
    assert "Files.Read.All" in scopes and "Sites.Read.All" in scopes
    assert "ReadWrite" not in scopes and "Mail" not in scopes
    assert sharepoint.tenant() == "organizations"  # personal accounts have no SharePoint
    with patch.object(settings, "outlook_tenant", "tenant-123"):
        assert sharepoint.tenant() == "tenant-123"
    assert gdrive.requested_scope().endswith("drive.readonly")


def test_kind_of_names_files_plainly():
    assert kind_of("a.PDF") == "pdf" and kind_of("x", "image/png") == "image" and kind_of("f", is_folder=True) == "folder"
    assert kind_of("b.xlsx") == "excel" and kind_of("c.docx") == "word" and kind_of("d.pptx") == "powerpoint"
    assert kind_of("blob.bin", "application/octet-stream") == "other"


# ---- short file ids ------------------------------------------------------------------------------------------------

def test_short_ids_round_trip_and_are_stable(on):
    refs = [{"d": "b!" + "x" * 90, "i": "01ABC" * 8, "name": "Contract.pdf"}, {"d": "b!y", "i": "02", "name": "Other.pdf"}]
    first = sp_store.ids.shorten_many(5, refs)
    assert all(s.startswith("sp_") and len(s) == 13 for s in first)
    assert sp_store.ids.shorten_many(5, refs) == first
    assert sp_store.ids.resolve(5, first[0]) == refs[0]
    assert sp_store.ids.shorten_many(6, refs) != first  # another person gets other ids


def test_an_unknown_wrong_store_or_malformed_id_is_refused_clearly(on):
    with pytest.raises(ToolInputError, match="Search again"):
        sp_store.ids.resolve(5, "sp_0123456789")
    sp_id = sp_store.ids.shorten_many(5, [{"d": "d", "i": "i", "name": "n"}])[0]
    with pytest.raises(ToolInputError, match="starts with gd_"):
        drive_store.ids.resolve(5, sp_id)
    with pytest.raises(ToolInputError):
        sp_store.ids.resolve(5, "AAMkAGY1MjViN2Vm" * 9)


def test_the_map_keeps_only_the_newest_files(on):
    refs = [{"d": "d", "i": str(n), "name": f"f{n}"} for n in range(MAX_ENTRIES + 20)]
    ids = sp_store.ids.shorten_many(5, refs)
    sp_store.ids.resolve(5, ids[-1])
    with pytest.raises(ToolInputError):
        sp_store.ids.resolve(5, ids[0])


def test_disconnect_also_forgets_the_ids(on):
    short = sp_store.ids.shorten_many(5, [{"d": "d", "i": "i", "name": "n"}])[0]
    sp_oauth.revoke(5)
    assert not sp_store.connected(5)
    sp_store.save(5, {"refresh_token": "rt", "scope": "Files.Read.All"})
    with pytest.raises(ToolInputError):
        sp_store.ids.resolve(5, short)


# ---- SharePoint ----------------------------------------------------------------------------------------------------

def hit(name="Contract.pdf", drive="DRV1", ident="ITEM1", web="https://z.sharepoint.com/sites/Finance/Shared Documents/Bills/Contract.pdf",
        folder=False):
    raw = {"id": ident, "name": name, "webUrl": web, "size": 2048, "lastModifiedDateTime": "2026-11-20T08:00:00Z",
           "parentReference": {"driveId": drive}}
    raw["folder" if folder else "file"] = {} if folder else {"mimeType": "application/pdf"}
    return raw


def search_reply(*items):
    return {"value": [{"hitsContainers": [{"hits": [{"resource": r} for r in items]}]}]}


def fake_graph(routes):
    calls = []

    def run(user_id, method, path, params=None, body=None, raw=False):
        calls.append((method, path, params, body))
        hit_ = routes.get((method, path))
        if hit_ is None:
            raise sp_client.ApiError("not found", 404)
        return hit_(params, body) if callable(hit_) else hit_
    return run, calls


def test_sharepoint_query_building():
    q, said = sp_client.build_query({"text": 'Desert "Line"', "file_type": "pdf", "newer_than_days": 30},
                                    today=dt.date(2026, 12, 9))
    assert q == "Desert Line (filetype:pdf) LastModifiedTime>=2026-11-09"
    assert said == 'words "Desert Line", pdf, changed since 2026-11-09'
    assert sp_client.build_query({}) == ("*", "newest")
    q, _ = sp_client.build_query({"file_type": "excel", "after": "2026-01-01"})
    assert "filetype:xlsx" in q and "LastModifiedTime>=2026-01-01" in q


def test_sharepoint_search_gives_short_ids_and_the_folder_from_the_address(on):
    run, calls = fake_graph({("POST", "/search/query"): search_reply(hit())})
    with patch.object(sp_client, "_request", side_effect=run):
        res = sp_tool.run("sharepoint_search_files", {"text": "contract", "file_type": "pdf"}, ctx())
    f = res["files"][0]
    assert res["count"] == 1 and f["file_id"].startswith("sp_") and f["kind"] == "pdf"
    assert f["folder"] == "Finance / Shared Documents / Bills" and f["name"] == "Contract.pdf"
    assert "DRV1" not in json.dumps(res) and "ITEM1" not in json.dumps(res)  # the model never sees Graph ids
    assert res["untrusted"] and sp_store.ids.resolve(5, f["file_id"])["i"] == "ITEM1"


def test_sharepoint_finds_a_word_at_the_start_of_a_file_name_and_lists_each_file_once(on):
    def answer(params, body):
        query = body["requests"][0]["query"]["queryString"]
        return search_reply(hit("Nimbus_Invoice_NCH-26-0310.pdf", ident="N1")) if query.startswith("filename:") \
            else search_reply(hit("Other.pdf", ident="O1"), hit("Nimbus_Invoice_NCH-26-0310.pdf", ident="N1"))
    run, calls = fake_graph({("POST", "/search/query"): answer})
    with patch.object(sp_client, "_request", side_effect=run):
        res = sp_tool.run("sharepoint_search_files", {"text": "Nimbus"}, ctx())
    assert [f["name"] for f in res["files"]] == ["Other.pdf", "Nimbus_Invoice_NCH-26-0310.pdf"]
    assert calls[1][3]["requests"][0]["query"]["queryString"] == "filename:Nimbus*"


def test_a_failing_name_search_does_not_lose_the_normal_results(on):
    def answer(params, body):
        if body["requests"][0]["query"]["queryString"].startswith("filename:"):
            raise sp_client.ApiError("bad query", 400)
        return search_reply(hit())
    run, _ = fake_graph({("POST", "/search/query"): answer})
    with patch.object(sp_client, "_request", side_effect=run):
        assert sp_tool.run("sharepoint_search_files", {"text": "contract"}, ctx())["count"] == 1


def test_sharepoint_folder_listing_starts_from_places_then_goes_inside(on):
    run, _ = fake_graph({
        ("GET", "/me/drive"): {"id": "ONE", "webUrl": "https://z-my.sharepoint.com/personal/a"},
        ("GET", "/sites"): {"value": [{"id": "S1", "displayName": "Finance"}]},
        ("GET", "/sites/S1/drives"): {"value": [{"id": "LIB1", "name": "Documents"}]},
        ("GET", "/drives/LIB1/items/root/children"): {"value": [
            {"id": "FOLD", "name": "Bills", "folder": {}, "webUrl": "https://z.sharepoint.com/sites/Finance/Documents/Bills"},
            {"id": "F2", "name": "Statement.xlsx", "file": {"mimeType": "x"}, "size": 5,
             "webUrl": "https://z.sharepoint.com/sites/Finance/Documents/Statement.xlsx"}], "@odata.nextLink": "more"}})
    with patch.object(sp_client, "_request", side_effect=run):
        start = sp_tool.run("sharepoint_list_folder", {}, ctx())
        names = [p["name"] for p in start["starting_points"]]
        assert names == ["My OneDrive", "Finance / Documents"]
        inside = sp_tool.run("sharepoint_list_folder", {"folder_id": start["starting_points"][1]["file_id"]}, ctx())
    assert [f["kind"] for f in inside["files"]] == ["folder", "excel"] and inside["more_not_shown"] is True
    with patch.object(sp_client, "_request", side_effect=run):
        with pytest.raises(ToolInputError, match="is a file"):
            sp_tool.run("sharepoint_list_folder", {"folder_id": inside["files"][1]["file_id"]}, ctx())


def test_sharepoint_download_limits(on):
    with patch.object(settings, "upload_max_bytes", 1024 * 1024):
        run, _ = fake_graph({("GET", "/drives/D/items/BIG"): {"name": "big.pdf", "size": 5 * 1024 * 1024, "file": {}},
                             ("GET", "/drives/D/items/DIR"): {"name": "dir", "folder": {}},
                             ("GET", "/drives/D/items/OK"): {"name": "ok.pdf", "size": 10, "file": {}}})
        with patch.object(sp_client, "_request", side_effect=run):
            with pytest.raises(reading.NotReadable, match="5.0 MB. The limit is 1 MB"):
                sp_client.download(5, {"d": "D", "i": "BIG"})
            with pytest.raises(reading.NotReadable, match="folder"):
                sp_client.download(5, {"d": "D", "i": "DIR"})
    with patch.object(sp_client, "_request", side_effect=lambda *a, **k: (
            {"name": "ok.pdf", "size": 10, "file": {}} if not k.get("raw") else b"%PDF")):
        assert sp_client.download(5, {"d": "D", "i": "OK"}) == (b"%PDF", "ok.pdf")


def test_sharepoint_errors_reach_the_person_or_the_model(on):
    with patch.object(sp_client, "_request", side_effect=sp_oauth.AuthError("SharePoint refused access. Connect "
                                                                           "SharePoint again.")):
        assert "Connect SharePoint again" in sp_tool.run("sharepoint_search_files", {}, ctx())["error"]
    with patch.object(sp_client, "_request", side_effect=sp_client.ApiError("It was not found.", 404)):
        with pytest.raises(ToolInputError, match="not found"):
            sp_tool.run("sharepoint_list_folder", {}, ctx())
    with patch.object(sp_client, "_request", side_effect=sp_client.ApiError("SharePoint answered 503.", 503)):
        assert "could not be reached" in sp_tool.run("sharepoint_search_files", {}, ctx())["error"]


# ---- Google Drive --------------------------------------------------------------------------------------------------

def drive_file(name="Statement.pdf", ident="G1", mime="application/pdf", parents=("P1",), size="2048"):
    return {"id": ident, "name": name, "mimeType": mime, "size": size, "modifiedTime": "2026-11-20T08:00:00.000Z",
            "parents": list(parents), "webViewLink": f"https://drive.google.com/file/d/{ident}/view"}


def fake_drive(routes):
    calls = []

    def run(user_id, path, params=None, raw=False):
        calls.append((path, params, raw))
        hit_ = routes.get(path)
        if hit_ is None:
            raise drive_client.ApiError("not found", 404)
        if isinstance(hit_, Exception):
            raise hit_
        return hit_(params) if callable(hit_) else hit_
    return run, calls


def test_drive_query_escapes_quotes_and_builds_filters():
    q, said = drive_client.build_query({"text": "O'Neil \\x", "file_type": "pdf", "folder_id": "FOLD",
                                        "newer_than_days": 7}, today=dt.date(2026, 12, 9))
    assert "name contains 'O\\'Neil'" in q and "fullText contains '\\\\x'" in q
    assert "mimeType = 'application/pdf'" in q and "'FOLD' in parents" in q
    assert "modifiedTime > '2026-12-02T00:00:00'" in q and q.startswith("trashed = false")
    assert "pdf" in said and "changed since 2026-12-02" in said
    assert drive_client.build_query({}) == ("trashed = false", "newest")


def test_drive_search_names_the_parent_folder_once_and_gives_short_ids(on):
    run, calls = fake_drive({"/files": {"files": [drive_file(), drive_file("Two.pdf", "G2"),
                                                   drive_file("Docs", "F1", drive_client.FOLDER, ("P1",), "0")]},
                             "/files/P1": {"name": "Bills"}})
    with patch.object(drive_client, "_call", side_effect=run):
        res = drive_tool.run("drive_search_files", {"text": "statement"}, ctx())
    assert [f["folder"] for f in res["files"]] == ["Bills", "Bills", "Bills"]
    assert [c[0] for c in calls].count("/files/P1") == 1
    assert res["files"][0]["file_id"].startswith("gd_") and res["files"][2]["kind"] == "folder"
    assert "G1" not in json.dumps(res["files"][0]["file_id"]) and res["count"] == 3
    assert drive_store.ids.resolve(5, res["files"][0]["file_id"]) == {"id": "G1", "name": "Statement.pdf"}


def test_drive_search_inside_a_folder_needs_a_folder_id(on):
    run, calls = fake_drive({"/files": {"files": [drive_file("Docs", "F1", drive_client.FOLDER, ())]}})
    with patch.object(drive_client, "_call", side_effect=run):
        folder = drive_tool.run("drive_search_files", {"file_type": "folder"}, ctx())["files"][0]["file_id"]
        drive_tool.run("drive_search_files", {"folder_id": folder}, ctx())
        assert "'F1' in parents" in calls[-1][1]["q"]
        a_file = drive_store.ids.shorten_many(5, [{"id": "G9", "name": "a.pdf"}])[0]
        with pytest.raises(ToolInputError, match="is a file"):
            drive_tool.run("drive_search_files", {"folder_id": a_file}, ctx())


def test_drive_exports_google_files_and_reads_normal_ones(on):
    run, calls = fake_drive({
        "/files/DOC": {"id": "DOC", "name": "Contract", "mimeType": "application/vnd.google-apps.document"},
        "/files/DOC/export": b"%PDF-doc",
        "/files/SHEET": {"id": "SHEET", "name": "Budget.xlsx", "mimeType": "application/vnd.google-apps.spreadsheet"},
        "/files/SHEET/export": b"xlsx",
        "/files/PDF": lambda p: b"%PDF-file" if p.get("alt") == "media" else
        {"id": "PDF", "name": "a.pdf", "mimeType": "application/pdf", "size": "9"}})
    with patch.object(drive_client, "_call", side_effect=run):
        assert drive_client.download(5, {"id": "DOC"}) == (b"%PDF-doc", "Contract.pdf")
        assert drive_client.download(5, {"id": "SHEET"}) == (b"xlsx", "Budget.xlsx")
        assert drive_client.download(5, {"id": "PDF"}) == (b"%PDF-file", "a.pdf")
    assert calls[1][1] == {"mimeType": "application/pdf"}


def test_drive_files_that_cannot_be_read_say_why(on):
    big = {"id": "B", "name": "big.zip", "mimeType": "application/zip", "size": str(50 * 1024 * 1024)}
    run, _ = fake_drive({
        "/files/FOLD": {"id": "FOLD", "name": "d", "mimeType": drive_client.FOLDER},
        "/files/FORM": {"id": "FORM", "name": "f", "mimeType": "application/vnd.google-apps.form"},
        "/files/B": big,
        "/files/HUGE": {"id": "HUGE", "name": "h", "mimeType": "application/vnd.google-apps.document"},
        "/files/HUGE/export": drive_client.ApiError("too big", 403, "exportSizeLimitExceeded"),
        "/files/LOCK": {"id": "LOCK", "name": "l.pdf", "mimeType": "application/pdf", "size": "5"}})
    with patch.object(drive_client, "_call", side_effect=run):
        for ref, text in (("FOLD", "folder"), ("FORM", "cannot be read"), ("B", "limit is 10 MB"), ("HUGE", "10 MB limit")):
            with pytest.raises(reading.NotReadable, match=text):
                drive_client.download(5, {"id": ref})


def test_drive_follows_a_shortcut_to_its_target(on):
    run, _ = fake_drive({
        "/files/SC": {"id": "SC", "name": "link", "mimeType": drive_client.SHORTCUT, "shortcutDetails": {"targetId": "T"}},
        "/files/T": lambda p: b"%PDF" if p.get("alt") == "media" else
        {"id": "T", "name": "real.pdf", "mimeType": "application/pdf", "size": "4"}})
    with patch.object(drive_client, "_call", side_effect=run):
        assert drive_client.download(5, {"id": "SC"}) == (b"%PDF", "real.pdf")


def test_drive_http_errors_are_told_plainly():
    def response(code, reason=""):
        return MagicMock(status_code=code, content=b"", json=lambda: {"error": {"errors": [{"reason": reason}]}})
    with patch.object(drive_oauth, "access_token", return_value="t"):
        with patch.object(drive_client.requests, "get", return_value=response(404)):
            with pytest.raises(drive_client.ApiError, match="not found"):
                drive_client._call(5, "/files/x")
        with patch.object(drive_client.requests, "get", return_value=response(403, "insufficientPermissions")):
            with pytest.raises(drive_oauth.AuthError, match="Connect Google Drive again"):
                drive_client._call(5, "/files/x")
        with patch.object(drive_client.requests, "get", return_value=response(403, "exportSizeLimitExceeded")):
            with pytest.raises(drive_client.ApiError) as e:
                drive_client._call(5, "/files/x/export")
        assert e.value.reason == "exportSizeLimitExceeded"


# ---- reading through the shared reader -----------------------------------------------------------------------------

def test_reading_files_uses_the_chat_reader_and_maps_results_to_file_ids(on):
    ids = sp_store.ids.shorten_many(5, [{"d": "D", "i": "1", "name": "A.pdf"}, {"d": "D", "i": "2", "name": "B.pdf"}])
    fetched = []

    def fetch(user_id, ref):
        fetched.append(ref["i"])
        return b"%PDF-" + ref["i"].encode(), ref["name"]

    def fake_read(content, att, ctx_, rows):
        return {"number": att["number"], "filename": att["filename"], "read": True,
                "fields": {"document_type": "tax_invoice", "grand_total": 100.0, "currency": "AED",
                           "document_number": att["filename"]}}
    with patch.object(gmail_tool, "read_file_bytes", side_effect=fake_read):
        res = reading.read_files({"file_ids": ids}, ctx(), sp_store.ids, fetch)
    assert fetched == ["1", "2"] and [f["file_id"] for f in res["files"]] == ids
    assert res["combined"][0]["grand_total"] == 200.0  # totals added in code
    assert "message_id" not in res and "attachments_on_email" not in res and "separate document" in res["note"]


def test_one_file_comes_back_flat_with_its_id(on):
    ids = sp_store.ids.shorten_many(5, [{"d": "D", "i": "1", "name": "A.pdf"}])
    with patch.object(gmail_tool, "read_file_bytes", return_value={"number": 1, "filename": "A.pdf", "read": True}):
        res = reading.read_files({"file_id": ids[0]}, ctx(), sp_store.ids, lambda u, r: (b"x", "A.pdf"))
    assert res["file_id"] == ids[0] and res["filename"] == "A.pdf" and "files" not in res


def test_an_unreadable_file_is_reported_not_raised(on):
    ids = sp_store.ids.shorten_many(5, [{"d": "D", "i": "1", "name": "A.pdf"}])

    def fetch(user_id, ref):
        raise reading.NotReadable("This file is 50.0 MB. The limit is 10 MB.")
    res = reading.read_files({"file_ids": ids}, ctx(), sp_store.ids, fetch)
    assert res["read"] is False and "50.0 MB" in res["note"] and res["file_id"] == ids[0]


def test_more_than_five_files_leave_the_rest_for_the_next_call(on):
    ids = sp_store.ids.shorten_many(5, [{"d": "D", "i": str(n), "name": f"{n}.pdf"} for n in range(7)])
    with patch.object(gmail_tool, "read_file_bytes",
                      side_effect=lambda c, att, x, r: {"number": att["number"], "filename": att["filename"], "read": True}):
        res = reading.read_files({"file_ids": ids}, ctx(), sp_store.ids, lambda u, r: (b"x", r["name"]))
    assert len(res["files"]) == 5 and [n["file_id"] for n in res["not_read"]] == ids[5:]


def test_a_missing_file_id_is_asked_for(on):
    with pytest.raises(ToolInputError, match="Give file_ids"):
        reading.read_files({}, ctx(), sp_store.ids, lambda u, r: (b"", ""))


# ---- agent wiring --------------------------------------------------------------------------------------------------

def test_tools_are_offered_only_to_a_connected_person(on):
    def offered(c):
        return {s["toolSpec"]["name"] for s in agent_tools.specs(c)}
    assert {"sharepoint_search_files", "sharepoint_list_folder", "sharepoint_read_file", "drive_search_files",
            "drive_read_file"} <= offered(ctx())
    sp_store.delete(5)
    names = offered(ctx())
    assert not any(n.startswith("sharepoint_") for n in names) and "drive_read_file" in names
    nobody = agent_tools.ToolContext(organization_ids=[1], subject="u", deadline=time.monotonic() + 30, user_id=None)
    assert not any(n.startswith(("sharepoint_", "drive_")) for n in offered(nobody))


def test_an_outside_ai_host_gets_no_file_tools(on):
    c = ctx()
    c.compact_law = True
    assert not sp_tool.offered(c) and not drive_tool.offered(c)


def test_executing_a_tool_that_is_not_connected_says_so(on):
    sp_store.delete(5)
    res, ok = agent_tools.execute("sharepoint_search_files", {}, ctx())
    assert not ok and "connect SharePoint" in res["error"]
    drive_store.delete(5)
    res, ok = agent_tools.execute("drive_search_files", {}, ctx())
    assert not ok and "connect Google Drive" in res["error"]


def test_execute_runs_the_connected_tools(on):
    run, _ = fake_graph({("POST", "/search/query"): search_reply(hit())})
    with patch.object(sp_client, "_request", side_effect=run):
        res, ok = agent_tools.execute("sharepoint_search_files", {"text": "x"}, ctx())
    assert ok and res["count"] == 1


def test_the_prompt_says_to_search_both_stores_only_when_both_are_connected(on):
    from gemini_brain.agent import loop
    assert loop._both_drives(ctx())
    sp_store.delete(5)
    assert not loop._both_drives(ctx())


def test_the_ap_agent_may_use_the_file_tools():
    from gemini_brain.agent import profiles
    ap = profiles.get("ap")
    assert {"sharepoint_read_file", "drive_search_files"} <= set(ap.tools)


# ---- routes --------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("key,store_mod,oauth_mod", [("sharepoint", sp_store, sp_oauth), ("gdrive", drive_store, drive_oauth)])
def test_status_connect_complete_and_disconnect(on, key, store_mod, oauth_mod):
    app.dependency_overrides[auth.get_current_user] = lambda: auth.CurrentUser(user_id=5, email="u@x",
                                                                               allowed_org_ids=[1])
    try:
        api = TestClient(app)
        s = api.get(f"/api/v1/{key}/status").json()
        assert s["available"] and s["connected"] and s["connect_origin"] == "https://assistant.example.com"
        url = api.post(f"/api/v1/{key}/connect", json={"return_to": "/"}).json()["url"]
        q = parse_qs(urlparse(url).query)
        assert q["redirect_uri"] == [f"https://assistant.example.com/api/v1/{key}/callback"]
        assert q["code_challenge_method"] == ["S256"] and "ReadWrite" not in url and "drive.file" not in url
        with patch.object(oauth_mod, "exchange", return_value=(5, "/", {"email": "demo@x.com"})) as ex:
            r = api.post(f"/api/v1/{key}/complete",
                         json={"url": f"http://localhost/api/v1/{key}/callback?code=C&state={q['state'][0]}"})
        assert r.json() == {"connected": True, "email": "demo@x.com"}
        assert ex.call_args.kwargs["expected_user"] == 5
        assert api.post(f"/api/v1/{key}/complete", json={"url": "http://x/?error=access_denied"}).status_code == 400
        assert api.post(f"/api/v1/{key}/complete", json={"url": "http://x/?nothing=1"}).status_code == 400
        r = api.post(f"/api/v1/{key}/disconnect").json()
        assert r["connected"] is False and r["manage_url"].startswith("https://")
        assert not store_mod.connected(5)
    finally:
        app.dependency_overrides.clear()


@pytest.mark.parametrize("key", ["sharepoint", "gdrive"])
def test_a_connector_that_is_off_reports_unavailable_and_refuses_to_connect(on, key):
    app.dependency_overrides[auth.get_current_user] = lambda: auth.CurrentUser(user_id=5, email="u@x",
                                                                               allowed_org_ids=[1])
    try:
        with patch.object(settings, f"{key}_enabled", False):
            api = TestClient(app)
            assert api.get(f"/api/v1/{key}/status").json() == {"available": False, "connected": False}
            assert api.post(f"/api/v1/{key}/connect", json={}).status_code == 404
    finally:
        app.dependency_overrides.clear()


@pytest.mark.parametrize("key", ["sharepoint", "gdrive"])
def test_the_callback_redirects_only_on_this_site_and_needs_no_login(on, key):
    api = TestClient(app)
    r = api.get(f"/api/v1/{key}/callback?error=access_denied", follow_redirects=False)
    assert r.status_code == 302 and r.headers["location"].startswith("/?")
    assert f"{key}=cancelled" in r.headers["location"]
    with patch.object(settings, "outlook_return_url", "https://assistant.example.com"), \
            patch.object(settings, "gmail_return_url", "https://assistant.example.com"):
        r = api.get(f"/api/v1/{key}/callback?code=x&state=forged", follow_redirects=False)
    assert r.headers["location"].startswith("https://assistant.example.com/?") and f"{key}=error" in r.headers["location"]


def test_the_callback_returns_to_the_chat_with_a_connected_notice(on):
    state_url = sp_oauth.auth_url(5, "/chat")
    state = parse_qs(urlparse(state_url).query)["state"][0]
    token = MagicMock(status_code=200, json=lambda: {
        "access_token": "AT", "refresh_token": "RT", "expires_in": 3600,
        "scope": "https://graph.microsoft.com/Files.Read.All https://graph.microsoft.com/Sites.Read.All"})
    me = MagicMock(status_code=200, json=lambda: {"mail": "a@zereco.com"})
    api = TestClient(app)
    with patch.object(sp_oauth.requests, "post", return_value=token), patch.object(sp_oauth.requests, "get", return_value=me):
        r = api.get(f"/api/v1/sharepoint/callback?code=C&state={state}", follow_redirects=False)
    assert r.headers["location"] == "/chat?sharepoint=connected"
    assert sp_store.load(5)["email"] == "a@zereco.com"


def test_sign_in_without_file_access_is_refused(on):
    state = parse_qs(urlparse(drive_oauth.auth_url(5)).query)["state"][0]
    res = MagicMock(status_code=200, json=lambda: {"access_token": "AT", "refresh_token": "RT", "expires_in": 3600,
                                                   "scope": "openid email"})
    with patch.object(drive_oauth.requests, "post", return_value=res):
        with pytest.raises(drive_oauth.AuthError, match="not granted"):
            drive_oauth.exchange("code", state)
