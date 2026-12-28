"""
test_mcp_gateway.py — the MCP server behind the Accutax gateway: sign-in on the Accutax page, a pass per call, and
what happens when the connection ends. The real Starlette app of the MCP server; the backend and the AI API are fakes
that check what they are sent.
"""
from __future__ import annotations

import base64
import hashlib
import json
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from starlette.testclient import TestClient

from gemini_brain.config.settings import settings
from gemini_brain.mcp_server.gateway import COOKIE, GatewayOAuthProvider, GatewayUpstream
from gemini_brain.mcp_server.server import build_server

ISSUER = "http://localhost:8012"
CALLBACK = "https://claude.ai/api/mcp/auth_callback"
SIGN_IN = "https://api.example.test/auth/mcp/login"
VERIFIER = "x" * 64
CONFIG = {"gatewayToAiKey": "g" * 43, "aiToGatewayKey": "a" * 43, "upstream": "https://ai.example.test",
          "resolveUrl": "https://api.example.test/internal/ai/resolve"}


def _challenge(verifier: str) -> str:
    return base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()


class Backend:
    """The Accutax backend's /internal/ai/mcp routes."""

    def __init__(self):
        self.codes: dict[str, str] = {}
        self.live: set[str] = set()
        self.passes: dict[str, tuple[str, str]] = {}
        self.refuse: tuple[int, dict] | None = None
        self.finished = 0
        self.lifetime = timedelta(days=30)

    def sign_in(self, challenge: str) -> str:
        code = f"code-{len(self.codes)}"
        self.codes[code] = challenge
        return code

    def __call__(self, request: httpx.Request) -> httpx.Response:
        assert request.url.host == "api.example.test"
        assert request.headers["authorization"] == f"Bearer {CONFIG['aiToGatewayKey']}"
        assert "cookie" not in request.headers and "origin" not in request.headers
        body, path = json.loads(request.content), request.url.path.removeprefix("/internal/ai/mcp")
        if path == "/token":
            if self.codes.pop(body["code"], None) != _challenge(body["code_verifier"]):
                return httpx.Response(401, json={"message": "no"})
            session = f"session-{len(self.live)}"
            self.live.add(session)
            expires = (datetime.now(timezone.utc) + self.lifetime).strftime("%Y-%m-%dT%H:%M:%S.000Z")
            return httpx.Response(200, json={"session": session, "user_id": 7, "email": "a@example.test",
                                             "expires_at": expires})
        if path == "/delegations":
            if self.refuse:
                return httpx.Response(self.refuse[0], json=self.refuse[1])
            if body["session"] not in self.live:
                return httpx.Response(410, json={"message": "over"})
            handle = f"pass-{len(self.passes)}-{self.finished}"
            self.passes[handle] = (body["method"], body["path"])
            return httpx.Response(200, json={"delegation": handle})
        if path == "/delegations/finish":
            del self.passes[body["delegation"]]
            self.finished += 1
            return httpx.Response(200, json={"ok": True})
        assert path == "/disconnect"
        self.live.discard(body["session"])
        return httpx.Response(200, json={"ok": True})


@pytest.fixture
def setup(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "mcp_sign_in_url", SIGN_IN)
    monkeypatch.setattr(settings, "mcp_audit_log", str(tmp_path / "audit.jsonl"))
    backend = Backend()

    def api(request: httpx.Request) -> httpx.Response:
        assert request.headers["authorization"] == f"Bearer {CONFIG['gatewayToAiKey']}"
        assert backend.passes[request.headers["x-accutax-delegation"]] == (request.method, request.url.path)
        return httpx.Response(200, json={"tenants": [{"id": 24, "name": "Acme", "display_name": "Acme"}]})

    upstream = GatewayUpstream("http://api", transport=httpx.MockTransport(api),
                               gateway_transport=httpx.MockTransport(backend), config=CONFIG)
    provider = GatewayOAuthProvider(upstream, issuer_url=ISSUER, state_dir=tmp_path)
    app = build_server(upstream, provider).streamable_http_app(stateless_http=True)
    with TestClient(app, base_url=ISSUER, follow_redirects=False) as client:
        yield client, provider, backend


def _start(client) -> tuple[str, str]:
    """Registers a client and opens the consent page. Returns the client id and the sign-in transaction."""
    client_id = client.post("/register", json={
        "client_name": "Claude", "redirect_uris": [CALLBACK], "token_endpoint_auth_method": "none",
        "grant_types": ["authorization_code", "refresh_token"], "response_types": ["code"]}).json()["client_id"]
    resp = client.get("/authorize", params={
        "response_type": "code", "client_id": client_id, "redirect_uri": CALLBACK, "state": "st8",
        "code_challenge": _challenge(VERIFIER), "code_challenge_method": "S256", "scope": "accutax.read"})
    page = client.get(resp.headers["location"].removeprefix(ISSUER))
    assert page.status_code == 200 and "Connect Claude to Accutax" in page.text
    assert 'type="password"' not in page.text
    return client_id, parse_qs(urlsplit(resp.headers["location"]).query)["txn"][0]


def _consent(client, txn) -> dict[str, str]:
    resp = client.post("/login", data={"txn": txn, "action": "allow"})
    assert resp.status_code == 303 and resp.headers["location"].startswith(SIGN_IN + "?")
    return {k: v[0] for k, v in parse_qs(urlsplit(resp.headers["location"]).query).items()}


def _connect(client, backend) -> tuple[str, dict]:
    client_id, txn = _start(client)
    trip = _consent(client, txn)
    back = client.get("/oauth/callback", params={"state": trip["state"], "code": backend.sign_in(trip["code_challenge"])})
    assert back.status_code == 303 and back.headers["location"].startswith(CALLBACK)
    query = parse_qs(urlsplit(back.headers["location"]).query)
    assert query["state"] == ["st8"]
    tokens = client.post("/token", data={"grant_type": "authorization_code", "code": query["code"][0],
                                         "client_id": client_id, "redirect_uri": CALLBACK, "code_verifier": VERIFIER})
    assert tokens.status_code == 200, tokens.text
    return client_id, tokens.json()


def _list_orgs(client, token):
    return client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                     "params": {"name": "list_organizations", "arguments": {}}},
                       headers={"Accept": "application/json, text/event-stream", "Authorization": f"Bearer {token}"})


class TestSignIn:

    def test_connect_and_call_a_tool(self, setup):
        client, _, backend = setup
        _, tokens = _connect(client, backend)
        assert "session-0" not in json.dumps(tokens)  # the host never holds the Accutax session
        resp = _list_orgs(client, tokens["access_token"])
        assert resp.status_code == 200 and "Acme" in resp.text
        assert backend.passes == {} and backend.finished == 1

    def test_state_and_challenge_have_the_shape_the_backend_accepts(self, setup):
        client, _, _ = setup
        trip = _consent(client, _start(client)[1])
        assert len(trip["state"]) == 43 and len(trip["code_challenge"]) == 43

    def test_another_browser_cannot_finish_the_sign_in(self, setup):
        client, _, backend = setup
        trip = _consent(client, _start(client)[1])
        code = backend.sign_in(trip["code_challenge"])
        own = client.cookies.get(COOKIE)
        for other in (None, "z" * 43):
            client.cookies.clear()
            if other:
                client.cookies.set(COOKIE, other)
            assert client.get("/oauth/callback", params={"state": trip["state"], "code": code}).status_code == 400
        client.cookies.clear()
        client.cookies.set(COOKIE, own)
        assert client.get("/oauth/callback", params={"state": trip["state"], "code": code}).status_code == 303

    def test_consent_needs_the_cookie_of_the_page(self, setup):
        client, _, _ = setup
        _, txn = _start(client)
        client.cookies.clear()
        assert client.post("/login", data={"txn": txn, "action": "allow"}).status_code == 400

    def test_return_works_once(self, setup):
        client, _, backend = setup
        trip = _consent(client, _start(client)[1])
        params = {"state": trip["state"], "code": backend.sign_in(trip["code_challenge"])}
        assert client.get("/oauth/callback", params=params).status_code == 303
        assert client.get("/oauth/callback", params=params).status_code == 400

    def test_cancel(self, setup):
        client, _, _ = setup
        resp = client.post("/login", data={"txn": _start(client)[1], "action": "deny"})
        assert parse_qs(urlsplit(resp.headers["location"]).query)["error"] == ["access_denied"]

    @pytest.mark.parametrize("params,text", [({"auth_error": "identity_link_required"}, "not linked"),
                                             ({"auth_error": "<script>"}, "could not sign you in"),
                                             ({"code": "made-up"}, "could not sign you in")])
    def test_failed_sign_in_is_explained(self, setup, params, text):
        client, _, _ = setup
        trip = _consent(client, _start(client)[1])
        resp = client.get("/oauth/callback", params={"state": trip["state"], **params})
        assert resp.status_code == 400 and text in resp.text and "<script>" not in resp.text


class TestConnectionEnds:

    def test_ended_session_makes_the_host_sign_in_again(self, setup):
        client, _, backend = setup
        _, tokens = _connect(client, backend)
        backend.live.clear()
        assert "Reconnect" in _list_orgs(client, tokens["access_token"]).text
        assert _list_orgs(client, tokens["access_token"]).status_code == 401

    @pytest.mark.parametrize("status,body,text", [(401, {}, "unavailable"), (503, {}, "unavailable"),
                                                  (403, {"message": "x"}, "Ask your company"),
                                                  (403, {"code": "mfa_enrollment_required"}, "two-step"),
                                                  (429, {}, "Too many")])
    def test_other_refusals_keep_the_connection(self, setup, status, body, text):
        client, _, backend = setup
        _, tokens = _connect(client, backend)
        backend.refuse = (status, body)
        assert text in _list_orgs(client, tokens["access_token"]).text
        backend.refuse = None
        assert "Acme" in _list_orgs(client, tokens["access_token"]).text

    def test_revoke_ends_the_accutax_session_even_after_a_refresh(self, setup):
        client, _, backend = setup
        client_id, first = _connect(client, backend)
        second = client.post("/token", data={"grant_type": "refresh_token", "refresh_token": first["refresh_token"],
                                             "client_id": client_id}).json()
        assert "Acme" in _list_orgs(client, second["access_token"]).text
        client.post("/revoke", data={"token": second["refresh_token"], "client_id": client_id, "client_secret": ""})
        assert backend.live == set()
        assert _list_orgs(client, second["access_token"]).status_code == 401

    def test_tokens_never_outlive_the_session(self, setup):
        client, _, backend = setup
        backend.lifetime = timedelta(minutes=10)
        assert _connect(client, backend)[1]["expires_in"] <= 600

    def test_state_survives_a_restart_and_is_encrypted(self, setup, tmp_path):
        client, provider, backend = setup
        _, tokens = _connect(client, backend)
        assert b"session-0" not in (tmp_path / "tokens.enc").read_bytes()
        reborn = GatewayOAuthProvider(provider._upstream, issuer_url=ISSUER, state_dir=tmp_path)
        assert reborn._live(tokens["access_token"], "access")["upstream"] == "session-0"


class TestSetup:

    def test_gateway_mode_builds_the_gateway_sign_in_without_a_jwt_secret(self, tmp_path, monkeypatch):
        from gemini_brain.mcp_server import gateway, server
        monkeypatch.delenv("JWT_SECRET", raising=False)
        monkeypatch.setattr(settings, "jwt_secret", "")
        monkeypatch.setattr(settings, "ai_auth_mode", "gateway")
        monkeypatch.setattr(settings, "mcp_state_dir", str(tmp_path))
        monkeypatch.setattr(settings, "mcp_sign_in_url", SIGN_IN)
        monkeypatch.setattr(gateway, "load_gateway_configuration", lambda path: CONFIG)
        with TestClient(server.build_server().streamable_http_app(stateless_http=True), base_url=ISSUER) as client:
            assert client.get("/oauth/callback").status_code == 400

    @pytest.mark.parametrize("url", ["", "http://api.example.test/auth/mcp/login", "https://api.example.test/x?y=1"])
    def test_sign_in_address_is_required_and_https(self, tmp_path, monkeypatch, url):
        monkeypatch.setattr(settings, "mcp_sign_in_url", url)
        with pytest.raises(RuntimeError, match="MCP_SIGN_IN_URL"):
            GatewayOAuthProvider(GatewayUpstream("http://api", config=CONFIG), issuer_url=ISSUER, state_dir=tmp_path)
