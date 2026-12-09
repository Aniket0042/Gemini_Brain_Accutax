"""
oauth.py — Google sign-in for Drive: the consent link, the code exchange, refreshing the access token, revoking.

Same design as gmail/oauth.py: the state sent to Google is encrypted with the token key and holds the Accutax AI user id,
the page to return to and the PKCE verifier; it expires after STATE_TTL seconds. So the callback needs no session of its
own: only a state this server made, recently, for that user, is accepted.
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

from gemini_brain import gdrive
from gemini_brain.gdrive import store

logger = logging.getLogger("gemini_brain.gdrive.oauth")

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
REVOKE_URL = "https://oauth2.googleapis.com/revoke"
ABOUT_URL = "https://www.googleapis.com/drive/v3/about"
MANAGE_URL = "https://myaccount.google.com/permissions"
STATE_TTL = 600
HTTP_TIMEOUT = 15


class AuthError(Exception):
    """Sign-in failed or the stored token no longer works. `message` is for the person."""

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


def _safe_return(path: Any) -> str:
    p = str(path or "/")
    return p if p.startswith("/") and not p.startswith("//") else "/"


def auth_url(user_id: int, return_to: str = "/") -> str:
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    state = store.encrypt({"u": int(user_id), "r": _safe_return(return_to), "v": verifier, "n": secrets.token_hex(8)})
    return AUTH_URL + "?" + urlencode({
        "client_id": gdrive.client_id(),
        "redirect_uri": gdrive.redirect_uri(),
        "response_type": "code",
        "scope": gdrive.requested_scope(),
        "access_type": "offline",
        "prompt": "consent",
        "include_granted_scopes": "false",
        "state": state,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    })


def read_state(state: str) -> Dict[str, Any]:
    try:
        data = store.decrypt(state or "", ttl=STATE_TTL)
    except Exception:  # noqa: BLE001 - forged, from another key, or too old
        raise AuthError("The Google Drive sign-in link expired or is not valid. Start again.") from None
    if not isinstance(data, dict) or "u" not in data or "v" not in data:
        raise AuthError("The Google Drive sign-in link is not valid. Start again.")
    return data


def _post(url: str, data: Dict[str, Any]) -> Dict[str, Any]:
    res = requests.post(url, data=data, timeout=HTTP_TIMEOUT)
    try:
        body = res.json()
    except ValueError:
        body = {}
    if res.status_code != 200:
        logger.warning("gdrive: %s answered %s: %s", url, res.status_code, body.get("error"))
        raise AuthError("Google did not accept the Google Drive sign-in. Connect Google Drive again.")
    return body


def account_address(access_token: str) -> Optional[str]:
    try:
        res = requests.get(ABOUT_URL, params={"fields": "user(emailAddress)"},
                           headers={"Authorization": f"Bearer {access_token}"}, timeout=HTTP_TIMEOUT)
        return (res.json().get("user") or {}).get("emailAddress") if res.status_code == 200 else None
    except Exception:  # noqa: BLE001
        return None


def exchange(code: str, state: str, expected_user: Optional[int] = None) -> Tuple[int, str, Dict[str, Any]]:
    """Swap the code Google sent back for tokens and store them. Returns (user id, return path, stored record).
    `expected_user`: the signed-in person finishing by pasting the link; the state must have been made for them."""
    data = read_state(state)
    if expected_user is not None and int(data["u"]) != int(expected_user):
        raise AuthError("This Google Drive sign-in link was started by someone else. Start again.")
    body = _post(TOKEN_URL, {
        "code": code, "client_id": gdrive.client_id(), "client_secret": gdrive.client_secret(),
        "redirect_uri": gdrive.redirect_uri(), "grant_type": "authorization_code", "code_verifier": data["v"],
    })
    rec = {
        "refresh_token": body.get("refresh_token"),
        "access_token": body.get("access_token"),
        "expires_at": time.time() + int(body.get("expires_in") or 0),
        "scope": body.get("scope"),
        "connected_at": time.time(),
    }
    if not gdrive.can_read(rec):
        raise AuthError("Google Drive access was not granted. Connect again and allow viewing your files.")
    if not rec["refresh_token"]:
        raise AuthError("Google sent no long-lived token. Remove Accutax AI from your Google account's "
                        "third-party access, then connect again.")
    rec["email"] = account_address(rec["access_token"]) if rec["access_token"] else None
    store.save(int(data["u"]), rec)
    return int(data["u"]), data.get("r") or "/", rec


def access_token(user_id: int) -> str:
    """A working access token for this user, refreshed when it is about to expire."""
    rec = store.load(user_id)
    if rec is None:
        raise AuthError("Google Drive is not connected. Connect Google Drive first.")
    if rec.get("access_token") and float(rec.get("expires_at") or 0) > time.time() + 60:
        return rec["access_token"]
    body = _post(TOKEN_URL, {
        "client_id": gdrive.client_id(), "client_secret": gdrive.client_secret(),
        "refresh_token": rec["refresh_token"], "grant_type": "refresh_token",
    })
    rec["access_token"] = body["access_token"]
    rec["expires_at"] = time.time() + int(body.get("expires_in") or 0)
    store.save(user_id, rec)
    return rec["access_token"]


def manage_url(record: Optional[Dict[str, Any]] = None) -> str:
    return MANAGE_URL


def revoke(user_id: int) -> bool:
    """Revoke the token at Google (best effort) and delete it here. Returns whether one was stored."""
    rec = store.load(user_id)
    if rec and rec.get("refresh_token"):
        try:
            requests.post(REVOKE_URL, data={"token": rec["refresh_token"]}, timeout=HTTP_TIMEOUT)
        except Exception as e:  # noqa: BLE001 - deleting it here is what matters
            logger.info("gdrive: revoke at Google failed: %s", e)
    return store.delete(user_id)
