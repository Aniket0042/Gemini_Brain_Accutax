"""
oauth.py — Google sign-in for Gmail: the consent link, the code exchange, refreshing the access token, revoking.

The state sent to Google is encrypted with GMAIL_TOKEN_KEY and holds the Accutax AI user id, the page to return to
and the PKCE verifier; it expires after STATE_TTL seconds. So the callback needs no session of its own: only a state
this server made, recently, for that user, is accepted.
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

from gemini_brain import gmail
from gemini_brain.config.settings import settings
from gemini_brain.gmail import store

logger = logging.getLogger("gemini_brain.gmail.oauth")

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
REVOKE_URL = "https://oauth2.googleapis.com/revoke"
PROFILE_URL = "https://gmail.googleapis.com/gmail/v1/users/me/profile"
STATE_TTL = 600
HTTP_TIMEOUT = 15


class GmailAuthError(Exception):
    """Sign-in failed or the stored token no longer works. `message` is for the person."""

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


def _safe_return(path: Any) -> str:
    """Only a path on this site (never another host), so the callback cannot redirect elsewhere."""
    p = str(path or "/")
    return p if p.startswith("/") and not p.startswith("//") else "/"


def auth_url(user_id: int, return_to: str = "/", write: bool = True) -> str:
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    state = store.encrypt({"u": int(user_id), "r": _safe_return(return_to), "v": verifier, "n": secrets.token_hex(8)})
    return AUTH_URL + "?" + urlencode({
        "client_id": settings.gmail_client_id,
        "redirect_uri": settings.gmail_redirect_uri,
        "response_type": "code",
        "scope": gmail.requested_scope(write),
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
        raise GmailAuthError("The Gmail sign-in link expired or is not valid. Start again.") from None
    if not isinstance(data, dict) or "u" not in data or "v" not in data:
        raise GmailAuthError("The Gmail sign-in link is not valid. Start again.")
    return data


def _post(url: str, data: Dict[str, Any]) -> Dict[str, Any]:
    res = requests.post(url, data=data, timeout=HTTP_TIMEOUT)
    try:
        body = res.json()
    except ValueError:
        body = {}
    if res.status_code != 200:
        logger.warning("gmail: %s answered %s: %s", url, res.status_code, body.get("error"))
        raise GmailAuthError("Google did not accept the Gmail sign-in. Connect Gmail again.")
    return body


def mailbox_address(access_token: str) -> Optional[str]:
    try:
        res = requests.get(PROFILE_URL, headers={"Authorization": f"Bearer {access_token}"}, timeout=HTTP_TIMEOUT)
        return res.json().get("emailAddress") if res.status_code == 200 else None
    except Exception:  # noqa: BLE001
        return None


def exchange(code: str, state: str, expected_user: Optional[int] = None) -> Tuple[int, str, Dict[str, Any]]:
    """Swap the code Google sent back for tokens and store them. Returns (user id, return path, stored record).
    `expected_user`: the signed-in person finishing by pasting the link; the state must have been made for them."""
    data = read_state(state)
    if expected_user is not None and int(data["u"]) != int(expected_user):
        raise GmailAuthError("This Gmail sign-in link was started by someone else. Start again.")
    body = _post(TOKEN_URL, {
        "code": code, "client_id": settings.gmail_client_id, "client_secret": settings.gmail_client_secret,
        "redirect_uri": settings.gmail_redirect_uri, "grant_type": "authorization_code", "code_verifier": data["v"],
    })
    granted = str(body.get("scope") or "").split()
    if gmail.READ_SCOPE not in granted and gmail.MODIFY_SCOPE not in granted:
        raise GmailAuthError("Gmail read access was not granted. Connect again and allow reading your email.")
    if not body.get("refresh_token"):
        raise GmailAuthError("Google sent no long-lived token. Remove Accutax AI from your Google account's "
                             "third-party access, then connect again.")
    rec = {
        "refresh_token": body["refresh_token"],
        "access_token": body.get("access_token"),
        "expires_at": time.time() + int(body.get("expires_in") or 0),
        "scope": body.get("scope"),
        "connected_at": time.time(),
    }
    rec["email"] = mailbox_address(rec["access_token"]) if rec["access_token"] else None
    store.save(int(data["u"]), rec)
    return int(data["u"]), data.get("r") or "/", rec


def access_token(user_id: int) -> str:
    """A working access token for this user, refreshed when it is about to expire."""
    rec = store.load(user_id)
    if rec is None:
        raise GmailAuthError("Gmail is not connected. Connect Gmail first.")
    if rec.get("access_token") and float(rec.get("expires_at") or 0) > time.time() + 60:
        return rec["access_token"]
    body = _post(TOKEN_URL, {
        "client_id": settings.gmail_client_id, "client_secret": settings.gmail_client_secret,
        "refresh_token": rec["refresh_token"], "grant_type": "refresh_token",
    })
    rec["access_token"] = body["access_token"]
    rec["expires_at"] = time.time() + int(body.get("expires_in") or 0)
    store.save(user_id, rec)
    return rec["access_token"]


def revoke(user_id: int) -> bool:
    """Revoke the token at Google (best effort) and delete it here. Returns whether one was stored."""
    rec = store.load(user_id)
    if rec and rec.get("refresh_token"):
        try:
            requests.post(REVOKE_URL, data={"token": rec["refresh_token"]}, timeout=HTTP_TIMEOUT)
        except Exception as e:  # noqa: BLE001 - deleting it here is what matters
            logger.info("gmail: revoke at Google failed: %s", e)
    return store.delete(user_id)
