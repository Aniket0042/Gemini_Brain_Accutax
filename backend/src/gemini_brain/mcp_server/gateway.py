"""The MCP server behind the Accutax gateway (AI_AUTH_MODE=gateway): sign-in and API calls.

There the AI API takes no user tokens. It answers only the gateway's key plus a pass ("delegation") that the
Accutax backend issued for one user, method and path. So this server:

- shows its consent page, then sends the person to the Accutax sign-in page (MCP_SIGN_IN_URL) and gets a one-time
  code back on /oauth/callback. It never sees a password;
- swaps the code for the handle of a session made for this connection, and keeps it encrypted. The host never
  gets it;
- asks the backend for a pass before every API call. The backend checks the session, the user and their finance
  permission each time, so signing out or losing access there ends it here.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import html
import logging
import re
import secrets
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Callable, Optional
from urllib.parse import urlencode, urlsplit

import httpx
from mcp.server.auth.provider import AccessToken, RefreshToken
from starlette.requests import Request
from starlette.responses import HTMLResponse, RedirectResponse, Response

from gemini_brain.api.gateway_authority import load_gateway_configuration
from gemini_brain.config.settings import settings
from gemini_brain.mcp_server.login_page import CONSENT_PAGE, FAILED_PAGE, GONE
from gemini_brain.mcp_server.oauth import _SECURITY_HEADERS, PENDING_SECONDS, AccutaxOAuthProvider, LoginFailed
from gemini_brain.mcp_server.upstream import _FIXED, Upstream, UpstreamError

logger = logging.getLogger("gemini_brain.mcp_server.gateway")

COOKIE = "accutax_mcp_sign_in"
_HANDLE = re.compile(r"[A-Za-z0-9_-]{43}")

_NOT_LINKED = "This sign-in is not linked to an Accutax account yet. Open the Accutax app, finish signing in there."
_REASONS = {
    "identity_link_required": _NOT_LINKED,
    "identity_existing_account_proof_required": _NOT_LINKED,
    "invitation_email_verification_required": "Confirm your email address in the Accutax app.",
    "registration_email_verification_required": "Confirm your email address in the Accutax app.",
    "unavailable": "Accutax sign-in is unavailable right now. Wait a few minutes.",
}
_TRY_AGAIN = "Accutax could not sign you in."


class GatewayUpstream(Upstream):
    """The API client for gateway mode. The "token" of a call is the session handle of the connection."""

    def __init__(self, base_url: str | None = None, *, transport: httpx.AsyncBaseTransport | None = None,
                 gateway_transport: httpx.AsyncBaseTransport | None = None, config: dict[str, str] | None = None):
        super().__init__(base_url, transport=transport)
        self._config = config or load_gateway_configuration(settings.ai_gateway_config_file)
        backend = urlsplit(self._config["resolveUrl"])
        self._backend = httpx.AsyncClient(
            base_url=f"{backend.scheme}://{backend.netloc}/internal/ai/mcp", transport=gateway_transport,
            headers={"Authorization": f"Bearer {self._config['aiToGatewayKey']}"}, follow_redirects=False,
            timeout=httpx.Timeout(20.0, connect=5.0),  # the backend may have to renew the sign-in first (8 s)
        )
        self.on_session_ended: Callable[[str], None] = lambda session: None

    @property
    def state_secret(self) -> str:
        return self._config["aiToGatewayKey"]

    async def _ask_backend(self, path: str, body: dict[str, Any]) -> httpx.Response:
        try:
            return await self._backend.post(path, json=body)
        except httpx.HTTPError as e:
            logger.warning("Accutax gateway %s failed: %s", path, type(e).__name__)
            raise UpstreamError(_FIXED[503]) from None

    async def _call(self, method: str, path: str, token: str, **kwargs: Any) -> Any:
        resp = await self._ask_backend("/delegations", {"session": token, "method": method, "path": f"/api/v1{path}"})
        if resp.status_code != 200:
            raise self._refusal(resp, token)
        delegation = resp.json()["delegation"]
        try:
            return await self._send(method, path, {"Authorization": f"Bearer {self._config['gatewayToAiKey']}",
                                                   "X-Accutax-Delegation": delegation}, **kwargs)
        finally:
            try:  # frees the user's place in the concurrency limit; the pass also expires by itself
                await self._ask_backend("/delegations/finish", {"delegation": delegation})
            except UpstreamError:
                pass

    def _refusal(self, resp: httpx.Response, session: str) -> UpstreamError:
        code = resp.status_code
        logger.info("Accutax gateway refused a pass: %s", code)
        if code == 410:  # signed out, expired, suspended: the host must run the sign-in again
            self.on_session_ended(session)
            return UpstreamError(_FIXED[401])
        if code == 403:
            needs_mfa = "mfa_enrollment_required" in resp.text
            if needs_mfa:
                return UpstreamError("Set up two-step verification in the Accutax app, then try again.")
            return UpstreamError("Your Accutax role cannot see all finance data in any company, which this connector "
                                 "needs. Ask your company's Accutax admin.")
        if code == 429:
            return UpstreamError("Too many Accutax requests at once. Wait a minute and try again.")
        # 401 = our own service key was refused: a setup fault, not the user's sign-in.
        return UpstreamError(_FIXED[503])

    async def redeem(self, code: str, verifier: str) -> dict[str, Any]:
        resp = await self._ask_backend("/token", {"code": code, "code_verifier": verifier})
        if resp.status_code != 200:
            logger.info("Accutax gateway refused a sign-in code: %s", resp.status_code)
            raise UpstreamError(_TRY_AGAIN)
        return resp.json()

    async def disconnect(self, session: str) -> None:
        resp = await self._ask_backend("/disconnect", {"session": session})
        if resp.status_code not in (200, 410):
            raise UpstreamError(_FIXED[503])

    async def aclose(self) -> None:
        await self._backend.aclose()
        await super().aclose()


@dataclass
class _Trip:
    """One visit to the Accutax sign-in page."""
    txn: str
    verifier: str
    browser: str
    expires_at: float


def _checked_sign_in_url() -> str:
    url = urlsplit(settings.mcp_sign_in_url)
    local = url.scheme == "http" and url.hostname in ("localhost", "127.0.0.1", "::1")
    if not url.hostname or (url.scheme != "https" and not local) or url.query or url.fragment:
        raise RuntimeError("AI_AUTH_MODE=gateway needs MCP_SIGN_IN_URL, e.g. https://api.example.com/auth/mcp/login")
    return settings.mcp_sign_in_url


class GatewayOAuthProvider(AccutaxOAuthProvider):
    """The same OAuth server for ChatGPT and Claude, with the sign-in done by the Accutax backend."""

    def __init__(self, upstream: GatewayUpstream, *, issuer_url: str, state_dir=None,
                 clock: Callable[[], float] = time.time):
        super().__init__(upstream, issuer_url=issuer_url, state_dir=state_dir, clock=clock,
                         state_secret=upstream.state_secret)
        self._sign_in_url = _checked_sign_in_url()
        self._trips: dict[str, _Trip] = {}
        upstream.on_session_ended = self.forget

    async def complete_login(self, txn: str, email: str, password: str) -> str:
        raise LoginFailed("Sign in on the Accutax sign-in page.")

    def leave_for_sign_in(self, txn: str, browser: str) -> Optional[str]:
        """The Accutax sign-in address for a consent given in this browser; None when the link has expired."""
        if self.pending(txn) is None:
            return None
        now = self._now()
        self._trips = {k: t for k, t in self._trips.items() if t.expires_at > now}
        state, verifier = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        self._trips[state] = _Trip(txn, verifier, browser, now + PENDING_SECONDS)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
        return f"{self._sign_in_url}?{urlencode({'state': state, 'code_challenge': challenge})}"

    async def return_from_sign_in(self, state: str, browser: str, code: str, error: str = "") -> Optional[str]:
        """Back from the sign-in page: the client's redirect with a fresh code; None when the link has expired."""
        trip = self._trips.get(state)
        # Only the browser that gave the consent may finish it, so nobody can be sent into someone else's sign-in.
        if trip is None or trip.expires_at <= self._now() or not hmac.compare_digest(trip.browser, browser):
            return None
        del self._trips[state]
        p = self.pending(trip.txn)
        if p is None:
            return None
        if error or not code:
            raise LoginFailed(_REASONS.get(error, _TRY_AGAIN))
        try:
            body = await self._upstream.redeem(code, trip.verifier)
        except UpstreamError as e:
            raise LoginFailed(str(e)) from None
        return self._grant(trip.txn, p, {
            "user_id": int(body["user_id"]), "email": body.get("email") or "", "session": body["session"],
            "session_exp": datetime.fromisoformat(body["expires_at"].replace("Z", "+00:00")).timestamp()})

    def _upstream_token(self, identity: dict[str, Any], access_seconds: int) -> str:
        return identity["session"]

    def _longest_seconds(self, identity: dict[str, Any]) -> int:
        return max(1, int(identity["session_exp"] - self._now()))

    @staticmethod
    def _session_of(rec: dict[str, Any]) -> Optional[str]:
        return rec.get("upstream") or (rec.get("identity") or {}).get("session")

    def forget(self, session: str) -> None:
        """The backend ended this session: drop its tokens, so the host gets a 401 and offers to connect again."""
        self._tokens.prune(lambda rec: self._session_of(rec) == session)

    async def revoke_token(self, token: AccessToken | RefreshToken) -> None:
        rec = self._tokens.get(hashlib.sha256(token.token.encode("utf-8")).hexdigest())
        await super().revoke_token(token)
        session = self._session_of(rec) if rec else None
        if session:
            try:
                await self._upstream.disconnect(session)
            except UpstreamError:
                logger.warning("The Accutax session of a revoked connection could not be ended; it expires by itself")

    def register_routes(self, server) -> None:
        register_sign_in_routes(server, self)


def _gone() -> Response:
    return HTMLResponse(GONE, status_code=400, headers=_SECURITY_HEADERS)


def register_sign_in_routes(server, provider: GatewayOAuthProvider) -> None:
    """/login (consent) and /oauth/callback (back from the Accutax sign-in page)."""
    secure = provider._issuer.startswith("https://")

    def browser_of(request: Request) -> str:
        value = request.cookies.get(COOKIE, "")
        return value if _HANDLE.fullmatch(value) else ""

    @server.custom_route("/login", methods=["GET", "POST"], include_in_schema=False)
    async def login(request: Request) -> Response:
        if request.method == "GET":
            txn = request.query_params.get("txn", "")
            p = provider.pending(txn)
            if p is None:
                return _gone()
            client = await provider.get_client(p.client_id)
            page = HTMLResponse(CONSENT_PAGE.format(
                client=html.escape(((client.client_name if client else None) or "An AI app")[:80]),
                host=html.escape(urlsplit(str(p.params.redirect_uri)).netloc), txn=html.escape(txn),
            ), headers=_SECURITY_HEADERS)
            # SameSite=Lax: another site can neither submit this form for the user nor read the value.
            page.set_cookie(COOKIE, browser_of(request) or secrets.token_urlsafe(32), max_age=PENDING_SECONDS,
                            httponly=True, secure=secure, samesite="lax")
            return page

        form = await request.form()
        txn, browser = str(form.get("txn") or ""), browser_of(request)
        if not browser:
            return _gone()
        target = provider.deny(txn) if form.get("action") != "allow" else provider.leave_for_sign_in(txn, browser)
        return RedirectResponse(target, status_code=303, headers=_SECURITY_HEADERS) if target else _gone()

    @server.custom_route("/oauth/callback", methods=["GET"], include_in_schema=False)
    async def callback(request: Request) -> Response:
        query = request.query_params
        try:
            target = await provider.return_from_sign_in(query.get("state", ""), browser_of(request),
                                                        query.get("code", ""), query.get("auth_error", ""))
        except LoginFailed as e:
            return HTMLResponse(FAILED_PAGE.format(message=html.escape(str(e))), status_code=400,
                                headers=_SECURITY_HEADERS)
        return RedirectResponse(target, status_code=303, headers=_SECURITY_HEADERS) if target else _gone()
