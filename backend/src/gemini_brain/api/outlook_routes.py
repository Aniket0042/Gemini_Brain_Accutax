"""
outlook_routes.py — Connect and disconnect a person's own Outlook (outlook/): status, the Microsoft sign-in link,
Microsoft's callback, finishing by pasting the address (for a server reached over plain HTTP), disconnect, and the
ZIP download.

The callback is the only route without the app's sign-in: Microsoft's browser redirect carries no Accutax AI token.
It trusts only the encrypted, short-lived state that /connect made for the signed-in person (outlook/oauth.py), and
it only redirects to a path on this site.
"""
from __future__ import annotations

import logging
import time
from typing import Any, Dict
from urllib.parse import parse_qs, urlencode, urlparse

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import FileResponse, RedirectResponse
from pydantic import BaseModel

from gemini_brain import outlook
from gemini_brain.api.auth import CurrentUser, get_current_user
from gemini_brain.config.settings import settings
from gemini_brain.outlook import oauth, store

logger = logging.getLogger("gemini_brain.api.outlook")

router = APIRouter(prefix="/api/v1/outlook", tags=["Outlook"])


def _audit(kind: str, **fields: Any) -> None:
    try:
        from gemini_brain.agent import audit
        audit.event(kind, **fields)
    except Exception as e:  # noqa: BLE001
        logger.warning("outlook audit not written: %s", e)


def _redirect_origin() -> str:
    u = urlparse(settings.outlook_redirect_uri or "")
    return f"{u.scheme}://{u.netloc}" if u.scheme and u.netloc else ""


def _domain(rec: Dict[str, Any]) -> str:
    return (rec.get("email") or "@").split("@")[-1]


@router.get("/status", summary="Whether Outlook is available and connected for this person")
def outlook_status(current_user: CurrentUser = Depends(get_current_user)) -> Dict[str, Any]:
    if not outlook.enabled():
        return {"available": False, "connected": False}
    rec = store.load(current_user.user_id)
    actions_on = bool(settings.outlook_actions_enabled)
    return {
        "available": True,
        "connected": rec is not None,
        "email": (rec or {}).get("email"),
        "connected_at": (rec or {}).get("connected_at"),
        "personal": outlook.personal(rec) if rec else None,
        "actions_available": actions_on,
        "actions": actions_on and rec is not None and outlook.can_modify(rec),
        "needs_reconnect": actions_on and rec is not None and not outlook.can_modify(rec),
        "connect_origin": _redirect_origin(),
        # The sign-in comes back to another host and then returns to the chat site: no paste step.
        "direct": bool(_return_base()),
        "manage_url": oauth.manage_url(rec) if rec else None,
    }


class ConnectBody(BaseModel):
    return_to: str = "/"
    #: Ask for the write permission (drafts and labels or categories) too. Off: read only, whatever the server allows.
    write: bool = True


@router.post("/connect", summary="The Microsoft sign-in link that connects this person's Outlook")
def outlook_connect(body: ConnectBody, current_user: CurrentUser = Depends(get_current_user)) -> Dict[str, Any]:
    if not outlook.enabled():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Outlook is not set up on this server")
    _audit("outlook_connect_started", user_id=current_user.user_id)
    return {"url": oauth.auth_url(current_user.user_id, body.return_to, write=body.write)}


def _return_base() -> str:
    """The chat site to send the person back to (settings.outlook_return_url), or "" for the same host."""
    u = urlparse(settings.outlook_return_url or "")
    return f"{u.scheme}://{u.netloc}" if u.scheme in ("http", "https") and u.netloc else ""


def _back(path: str, result: str, message: str = "") -> RedirectResponse:
    q = {"outlook": result, **({"outlook_message": message[:200]} if message else {})}
    sep = "&" if "?" in path else "?"
    return RedirectResponse(url=f"{_return_base()}{path}{sep}{urlencode(q)}", status_code=status.HTTP_302_FOUND)


@router.get("/callback", include_in_schema=False)
def outlook_callback(code: str = Query(""), state: str = Query(""), error: str = Query("")) -> RedirectResponse:
    if error or not code:
        return _back("/", "cancelled", "Outlook was not connected.")
    try:
        user_id, return_to, rec = oauth.exchange(code, state)
    except oauth.OutlookAuthError as e:
        _audit("outlook_connect_failed", reason=e.message)
        return _back("/", "error", e.message)
    except Exception:  # noqa: BLE001
        logger.exception("outlook: callback failed")
        return _back("/", "error", "Outlook could not be connected. Try again.")
    _audit("outlook_connected", user_id=user_id, mailbox_domain=_domain(rec))
    return _back(return_to, "connected")


class CompleteBody(BaseModel):
    url: str


@router.post("/complete", summary="Finish connecting Outlook with the address Microsoft's sign-in ended on")
def outlook_complete(body: CompleteBody, current_user: CurrentUser = Depends(get_current_user)) -> Dict[str, Any]:
    """For a server reached over plain HTTP: Microsoft sends the browser back to localhost, where nothing answers.
    The person copies that page's address and pastes it here. The state must have been made for this person."""
    if not outlook.enabled():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Outlook is not set up on this server")
    raw = (body.url or "").strip()
    query = urlparse(raw).query if "?" in raw else raw
    params = {k: v[0] for k, v in parse_qs(query).items()}
    if params.get("error"):
        raise HTTPException(status_code=400, detail="Outlook access was not allowed. Start again and allow reading email.")
    if not params.get("code") or not params.get("state"):
        raise HTTPException(status_code=400, detail="Paste the full address of the page Microsoft opened (it contains code=).")
    try:
        _, _, rec = oauth.exchange(params["code"], params["state"], expected_user=current_user.user_id)
    except oauth.OutlookAuthError as e:
        _audit("outlook_connect_failed", user_id=current_user.user_id, reason=e.message)
        raise HTTPException(status_code=400, detail=e.message) from None
    _audit("outlook_connected", user_id=current_user.user_id, mailbox_domain=_domain(rec), via="paste")
    return {"connected": True, "email": rec.get("email")}


@router.post("/disconnect", summary="Disconnect this person's Outlook (deletes the stored token)")
def outlook_disconnect(current_user: CurrentUser = Depends(get_current_user)) -> Dict[str, Any]:
    rec = store.load(current_user.user_id)
    removed = oauth.revoke(current_user.user_id)
    _audit("outlook_disconnected", user_id=current_user.user_id, had_token=removed)
    return {"connected": False, "manage_url": oauth.manage_url(rec)}


@router.get("/exports/{action_id}", summary="Download a ZIP of Outlook attachments the person built from a chat card")
def outlook_export(action_id: str, current_user: CurrentUser = Depends(get_current_user)) -> FileResponse:
    from gemini_brain.actions import pending
    from gemini_brain.gmail import actions as shared
    from gemini_brain.outlook import actions as outlook_actions
    action = pending.get_for(action_id, user_id=current_user.user_id) if pending.valid_id(action_id) else None
    if action is None or action.kind != outlook_actions.EXPORT or action.status != pending.DONE:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "That ZIP was not found.")
    path = shared.export_path(action.id)
    if not path.exists() or time.time() - path.stat().st_mtime > shared.EXPORT_TTL_SECONDS:
        raise HTTPException(status.HTTP_410_GONE, "That ZIP expired. Ask again to build a new one.")
    _audit("outlook_export_downloaded", user_id=current_user.user_id, action_id=action.id)
    return FileResponse(path, media_type="application/zip", filename="outlook-attachments.zip")
