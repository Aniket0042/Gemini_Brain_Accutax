"""
oauth.py — Microsoft sign-in for SharePoint: the consent link, the code exchange, refreshing the access token.

Same design as outlook/oauth.py: the state sent to Microsoft is encrypted with the token key and holds the Accutax AI
user id, the page to return to and the PKCE verifier; it expires after STATE_TTL seconds. Confidential Web client plus
PKCE. Microsoft has no endpoint that revokes one app's refresh token: disconnect deletes it here, and the person can
remove the app at myapps.microsoft.com.
"""
from __future__ import annotations

import base64
import hashlib
import logging
import secrets
import time
from typing import Any, Dict, Optional, Tuple
from urllib.parse import urlencode

import requests

from gemini_brain import sharepoint
from gemini_brain.sharepoint import store

logger = logging.getLogger("gemini_brain.sharepoint.oauth")

LOGIN = "https://login.microsoftonline.com"
ME_URL = "https://graph.microsoft.com/v1.0/me"
STATE_TTL = 600
HTTP_TIMEOUT = 15
MANAGE_URL = "https://myapps.microsoft.com"


class AuthError(Exception):
    """Sign-in failed or the stored token no longer works. `message` is for the person."""

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


def _url(kind: str) -> str:
    return f"{LOGIN}/{sharepoint.tenant()}/oauth2/v2.0/{kind}"


def _safe_return(path: Any) -> str:
    p = str(path or "/")
    return p if p.startswith("/") and not p.startswith("//") else "/"


def auth_url(user_id: int, return_to: str = "/") -> str:
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    state = store.encrypt({"u": int(user_id), "r": _safe_return(return_to), "v": verifier, "n": secrets.token_hex(8)})
    return _url("authorize") + "?" + urlencode({
        "client_id": sharepoint.client_id(),
        "redirect_uri": sharepoint.redirect_uri(),
        "response_type": "code",
        "response_mode": "query",
        "scope": " ".join(sharepoint.requested_scopes()),
        "prompt": "select_account",
        "state": state,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    })


def read_state(state: str) -> Dict[str, Any]:
    try:
        data = store.decrypt(state or "", ttl=STATE_TTL)
    except Exception:  # noqa: BLE001 - forged, from another key, or too old
        raise AuthError("The SharePoint sign-in link expired or is not valid. Start again.") from None
    if not isinstance(data, dict) or "u" not in data or "v" not in data:
        raise AuthError("The SharePoint sign-in link is not valid. Start again.")
    return data


def _post(data: Dict[str, Any]) -> Dict[str, Any]:
    res = requests.post(_url("token"), data={**data, "client_id": sharepoint.client_id(),
                                             "client_secret": sharepoint.client_secret()}, timeout=HTTP_TIMEOUT)
    try:
        body = res.json()
    except ValueError:
        body = {}
    if res.status_code != 200:
        logger.warning("sharepoint: token endpoint answered %s: %s %s", res.status_code, body.get("error"),
                       (body.get("error_codes") or [""])[0])
        if body.get("error") == "invalid_grant":
            raise AuthError("Microsoft no longer accepts the SharePoint sign-in. Connect SharePoint again.")
        raise AuthError("Microsoft did not accept the SharePoint sign-in. Connect SharePoint again.")
    return body


def account_address(access_token: str) -> Optional[str]:
    try:
        res = requests.get(ME_URL, params={"$select": "mail,userPrincipalName"},
                           headers={"Authorization": f"Bearer {access_token}"}, timeout=HTTP_TIMEOUT)
        if res.status_code != 200:
            return None
        me = res.json()
        return me.get("mail") or me.get("userPrincipalName")
    except Exception:  # noqa: BLE001
        return None


def exchange(code: str, state: str, expected_user: Optional[int] = None) -> Tuple[int, str, Dict[str, Any]]:
    """Swap the code Microsoft sent back for tokens and store them. Returns (user id, return path, stored record).
    `expected_user`: the signed-in person finishing by pasting the link; the state must have been made for them."""
    data = read_state(state)
    if expected_user is not None and int(data["u"]) != int(expected_user):
        raise AuthError("This SharePoint sign-in link was started by someone else. Start again.")
    body = _post({"grant_type": "authorization_code", "code": code, "redirect_uri": sharepoint.redirect_uri(),
                  "code_verifier": data["v"], "scope": " ".join(sharepoint.requested_scopes())})
    rec = {
        "refresh_token": body.get("refresh_token"),
        "access_token": body.get("access_token"),
        "expires_at": time.time() + int(body.get("expires_in") or 0),
        "scope": body.get("scope"),
        "connected_at": time.time(),
    }
    if not sharepoint.can_read(rec):
        raise AuthError("File access was not granted. Connect again and allow reading your files. A work account "
                        "may need an administrator to approve it first.")
    if not rec["refresh_token"]:
        raise AuthError("Microsoft sent no long-lived token. Connect SharePoint again.")
    rec["email"] = account_address(rec["access_token"]) if rec["access_token"] else None
    store.save(int(data["u"]), rec)
    return int(data["u"]), data.get("r") or "/", rec


def access_token(user_id: int) -> str:
    """A working access token for this user, refreshed when it is about to expire."""
    rec = store.load(user_id)
    if rec is None:
        raise AuthError("SharePoint is not connected. Connect SharePoint first.")
    if rec.get("access_token") and float(rec.get("expires_at") or 0) > time.time() + 60:
        return rec["access_token"]
    body = _post({"grant_type": "refresh_token", "refresh_token": rec["refresh_token"],
                  "scope": " ".join(sharepoint.normalize_scopes(rec.get("scope")) or sharepoint.requested_scopes())})
    rec["access_token"] = body["access_token"]
    rec["expires_at"] = time.time() + int(body.get("expires_in") or 0)
    if body.get("refresh_token"):
        rec["refresh_token"] = body["refresh_token"]
    store.save(user_id, rec)
    return rec["access_token"]


def manage_url(record: Optional[Dict[str, Any]] = None) -> str:
    return MANAGE_URL


def revoke(user_id: int) -> bool:
    """Delete the stored token. Returns whether one was stored."""
    return store.delete(user_id)
