"""
oauth.py — Microsoft sign-in for Outlook: the consent link, the code exchange, refreshing the access token.

Same design as gmail/oauth.py: the state sent to Microsoft is encrypted with OUTLOOK_TOKEN_KEY and holds the Accutax
AI user id, the page to return to and the PKCE verifier; it expires after STATE_TTL seconds. The app is a confidential
Web client (client secret) and uses PKCE as well.

Microsoft has no endpoint that revokes one app's refresh token: disconnect deletes it here, and the person can remove
the app from their Microsoft account (account.live.com/consent/Manage, or myapps.microsoft.com for work accounts).
"""
from __future__ import annotations

import base64
import hashlib
import json
import logging
import secrets
import time
from typing import Any, Dict, Optional, Tuple
from urllib.parse import urlencode

import requests

from gemini_brain import outlook
from gemini_brain.config.settings import settings
from gemini_brain.outlook import store

logger = logging.getLogger("gemini_brain.outlook.oauth")

LOGIN = "https://login.microsoftonline.com"
ME_URL = "https://graph.microsoft.com/v1.0/me"
STATE_TTL = 600
HTTP_TIMEOUT = 15
#: Where a person removes Accutax AI from their Microsoft account.
MANAGE_PERSONAL = "https://account.live.com/consent/Manage"
MANAGE_WORK = "https://myapps.microsoft.com"


class OutlookAuthError(Exception):
    """Sign-in failed or the stored token no longer works. `message` is for the person."""

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


def _tenant() -> str:
    return (settings.outlook_tenant or "common").strip() or "common"


def _url(kind: str) -> str:
    return f"{LOGIN}/{_tenant()}/oauth2/v2.0/{kind}"


def _safe_return(path: Any) -> str:
    p = str(path or "/")
    return p if p.startswith("/") and not p.startswith("//") else "/"


def auth_url(user_id: int, return_to: str = "/", write: bool = True) -> str:
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    state = store.encrypt({"u": int(user_id), "r": _safe_return(return_to), "v": verifier, "n": secrets.token_hex(8)})
    return _url("authorize") + "?" + urlencode({
        "client_id": settings.outlook_client_id,
        "redirect_uri": settings.outlook_redirect_uri,
        "response_type": "code",
        "response_mode": "query",
        "scope": " ".join(outlook.requested_scopes(write)),
        "prompt": "select_account",
        "state": state,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    })


def read_state(state: str) -> Dict[str, Any]:
    try:
        data = store.decrypt(state or "", ttl=STATE_TTL)
    except Exception:  # noqa: BLE001 - forged, from another key, or too old
        raise OutlookAuthError("The Outlook sign-in link expired or is not valid. Start again.") from None
    if not isinstance(data, dict) or "u" not in data or "v" not in data:
        raise OutlookAuthError("The Outlook sign-in link is not valid. Start again.")
    return data


def _post(data: Dict[str, Any]) -> Dict[str, Any]:
    res = requests.post(_url("token"), data={**data, "client_id": settings.outlook_client_id,
                                             "client_secret": settings.outlook_client_secret}, timeout=HTTP_TIMEOUT)
    try:
        body = res.json()
    except ValueError:
        body = {}
    if res.status_code != 200:
        logger.warning("outlook: token endpoint answered %s: %s %s", res.status_code, body.get("error"),
                       (body.get("error_codes") or [""])[0])
        if body.get("error") == "invalid_grant":
            raise OutlookAuthError("Microsoft no longer accepts the Outlook sign-in. Connect Outlook again.")
        raise OutlookAuthError("Microsoft did not accept the Outlook sign-in. Connect Outlook again.")
    return body


def _claims(id_token: Optional[str]) -> Dict[str, Any]:
    """The id token's claims, read without checking its signature: only the tenant id is taken from it, to pick the
    right Outlook web address. Nothing is trusted or authorized on it."""
    try:
        part = (id_token or "").split(".")[1]
        return json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))
    except Exception:  # noqa: BLE001
        return {}


def mailbox_address(access_token: str) -> Optional[str]:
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
        raise OutlookAuthError("This Outlook sign-in link was started by someone else. Start again.")
    body = _post({"grant_type": "authorization_code", "code": code, "redirect_uri": settings.outlook_redirect_uri,
                  "code_verifier": data["v"], "scope": " ".join(outlook.requested_scopes())})
    rec = {
        "refresh_token": body.get("refresh_token"),
        "access_token": body.get("access_token"),
        "expires_at": time.time() + int(body.get("expires_in") or 0),
        "scope": body.get("scope"),
        "connected_at": time.time(),
        "tenant_id": _claims(body.get("id_token")).get("tid"),
    }
    if not outlook.can_read(rec):
        raise OutlookAuthError("Outlook mail access was not granted. Connect again and allow reading your email.")
    if not rec["refresh_token"]:
        raise OutlookAuthError("Microsoft sent no long-lived token. Connect Outlook again.")
    rec["email"] = mailbox_address(rec["access_token"]) if rec["access_token"] else None
    store.save(int(data["u"]), rec)
    return int(data["u"]), data.get("r") or "/", rec


def access_token(user_id: int) -> str:
    """A working access token for this user, refreshed when it is about to expire. Microsoft may send a new refresh
    token with each refresh: it replaces the stored one."""
    rec = store.load(user_id)
    if rec is None:
        raise OutlookAuthError("Outlook is not connected. Connect Outlook first.")
    if rec.get("access_token") and float(rec.get("expires_at") or 0) > time.time() + 60:
        return rec["access_token"]
    body = _post({"grant_type": "refresh_token", "refresh_token": rec["refresh_token"],
                  "scope": " ".join(outlook.normalize_scopes(rec.get("scope")) or outlook.requested_scopes())})
    rec["access_token"] = body["access_token"]
    rec["expires_at"] = time.time() + int(body.get("expires_in") or 0)
    if body.get("refresh_token"):
        rec["refresh_token"] = body["refresh_token"]
    store.save(user_id, rec)
    return rec["access_token"]


def manage_url(record: Optional[Dict[str, Any]]) -> str:
    return MANAGE_PERSONAL if outlook.personal(record) else MANAGE_WORK


def revoke(user_id: int) -> bool:
    """Delete the stored token. Returns whether one was stored."""
    return store.delete(user_id)
