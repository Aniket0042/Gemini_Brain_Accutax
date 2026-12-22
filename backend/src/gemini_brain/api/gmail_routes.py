"""
gmail_routes.py — Connect and disconnect a person's own Gmail (gmail/): status, the Google sign-in link, Google's
callback, and disconnect.

The callback is the only route without the app's sign-in: Google's browser redirect carries no Accutax AI token. It
trusts only the encrypted, short-lived state that /connect made for the signed-in person (gmail/oauth.py), and it
only redirects to a path on this site.
"""
from __future__ import annotations

import logging
from typing import Any, Dict
from urllib.parse import urlencode, urlparse

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import FileResponse, RedirectResponse
from pydantic import BaseModel

from gemini_brain import gmail
from gemini_brain.api.auth import CurrentUser, get_current_user
from gemini_brain.config.settings import settings
from gemini_brain.gmail import oauth, store

logger = logging.getLogger("gemini_brain.api.gmail")

router = APIRouter(prefix="/api/v1/gmail", tags=["Gmail"])


def _audit(kind: str, **fields: Any) -> None:
    try:
        from gemini_brain.agent import audit
        audit.event(kind, **fields)
    except Exception as e:  # noqa: BLE001
        logger.warning("gmail audit not written: %s", e)


def _redirect_origin() -> str:
    u = urlparse(settings.gmail_redirect_uri or "")
    return f"{u.scheme}://{u.netloc}" if u.scheme and u.netloc else ""


@router.get("/status", summary="Whether Gmail is available and connected for this person")
def gmail_status(current_user: CurrentUser = Depends(get_current_user)) -> Dict[str, Any]:
    if not gmail.enabled():
        return {"available": False, "connected": False}
    rec = store.load(current_user.user_id)
    return {
        "available": True,
        "connected": rec is not None,
        "email": (rec or {}).get("email"),
        "connected_at": (rec or {}).get("connected_at"),
        # Gmail actions (drafts, labels, ZIP): on for this server, and whether this sign-in allows them.
        "actions_available": bool(settings.gmail_actions_enabled),
        "actions": bool(settings.gmail_actions_enabled) and rec is not None and gmail.can_modify(rec),
        "needs_reconnect": bool(settings.gmail_actions_enabled) and rec is not None and not gmail.can_modify(rec),
        # Google sends the browser back here only; the connect button works from this origin.
        "connect_origin": _redirect_origin(),
        # The sign-in comes back to another host and then returns to the chat site: no paste step.
        "direct": bool(_return_base()),
    }


class ConnectBody(BaseModel):
    return_to: str = "/"
    #: Ask for the write permission (drafts and labels or categories) too. Off: read only, whatever the server allows.
    write: bool = True


@router.post("/connect", summary="The Google sign-in link that connects this person's Gmail (read only)")
def gmail_connect(body: ConnectBody, current_user: CurrentUser = Depends(get_current_user)) -> Dict[str, Any]:
    if not gmail.enabled():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Gmail is not set up on this server")
    _audit("gmail_connect_started", user_id=current_user.user_id)
    return {"url": oauth.auth_url(current_user.user_id, body.return_to, write=body.write)}


def _return_base() -> str:
    """The chat site to send the person back to (settings.gmail_return_url), or "" for the same host."""
    u = urlparse(settings.gmail_return_url or "")
    return f"{u.scheme}://{u.netloc}" if u.scheme in ("http", "https") and u.netloc else ""


def _back(path: str, result: str, message: str = "") -> RedirectResponse:
    q = {"gmail": result, **({"gmail_message": message[:200]} if message else {})}
    sep = "&" if "?" in path else "?"
    return RedirectResponse(url=f"{_return_base()}{path}{sep}{urlencode(q)}", status_code=status.HTTP_302_FOUND)


@router.get("/callback", include_in_schema=False)
def gmail_callback(code: str = Query(""), state: str = Query(""), error: str = Query("")) -> RedirectResponse:
    if error or not code:
        return _back("/", "cancelled", "Gmail was not connected.")
    try:
        user_id, return_to, rec = oauth.exchange(code, state)
    except oauth.GmailAuthError as e:
        _audit("gmail_connect_failed", reason=e.message)
        return _back("/", "error", e.message)
    except Exception:  # noqa: BLE001
        logger.exception("gmail: callback failed")
        return _back("/", "error", "Gmail could not be connected. Try again.")
    _audit("gmail_connected", user_id=user_id, mailbox_domain=(rec.get("email") or "@").split("@")[-1])
    return _back(return_to, "connected")


class CompleteBody(BaseModel):
    url: str


@router.post("/complete", summary="Finish connecting Gmail with the address Google's sign-in ended on")
def gmail_complete(body: CompleteBody, current_user: CurrentUser = Depends(get_current_user)) -> Dict[str, Any]:
    """For a server reached over plain HTTP: Google can only send the browser back to localhost, where nothing
    answers. The person copies that page's address and pastes it here; the code and state in it finish the sign-in.
    The state must have been made for this signed-in person."""
    if not gmail.enabled():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Gmail is not set up on this server")
    from urllib.parse import parse_qs
    raw = (body.url or "").strip()
    query = urlparse(raw).query if "?" in raw else raw
    params = {k: v[0] for k, v in parse_qs(query).items()}
    if params.get("error"):
        raise HTTPException(status_code=400, detail="Gmail access was not allowed. Start again and allow reading email.")
    if not params.get("code") or not params.get("state"):
        raise HTTPException(status_code=400, detail="Paste the full address of the page Google opened (it contains code=).")
    try:
        _, _, rec = oauth.exchange(params["code"], params["state"], expected_user=current_user.user_id)
    except oauth.GmailAuthError as e:
        _audit("gmail_connect_failed", user_id=current_user.user_id, reason=e.message)
        raise HTTPException(status_code=400, detail=e.message) from None
    _audit("gmail_connected", user_id=current_user.user_id, mailbox_domain=(rec.get("email") or "@").split("@")[-1],
           via="paste")
    return {"connected": True, "email": rec.get("email")}


@router.post("/disconnect", summary="Disconnect this person's Gmail and revoke the token at Google")
def gmail_disconnect(current_user: CurrentUser = Depends(get_current_user)) -> Dict[str, Any]:
    removed = oauth.revoke(current_user.user_id)
    _audit("gmail_disconnected", user_id=current_user.user_id, had_token=removed)
    return {"connected": False}


@router.get("/exports/{action_id}", summary="Download a ZIP of mail attachments the person built from a chat card")
def gmail_export(action_id: str, current_user: CurrentUser = Depends(get_current_user)) -> FileResponse:
    from gemini_brain.actions import pending
    from gemini_brain.gmail import actions as gmail_actions
    action = pending.get_for(action_id, user_id=current_user.user_id) if pending.valid_id(action_id) else None
    if action is None or action.kind != gmail_actions.EXPORT or action.status != pending.DONE:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "That ZIP was not found.")
    path = gmail_actions.export_path(action.id)
    import time as _time
    if not path.exists() or _time.time() - path.stat().st_mtime > gmail_actions.EXPORT_TTL_SECONDS:
        raise HTTPException(status.HTTP_410_GONE, "That ZIP expired. Ask again to build a new one.")
    _audit("gmail_export_downloaded", user_id=current_user.user_id, action_id=action.id)
    return FileResponse(path, media_type="application/zip", filename="mail-attachments.zip")
