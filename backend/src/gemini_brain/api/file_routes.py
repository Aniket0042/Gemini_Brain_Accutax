"""
file_routes.py — Connect and disconnect a person's own SharePoint / OneDrive and Google Drive (sharepoint/, gdrive/):
status, the sign-in link, the provider's callback, finishing by pasting the address (for a server reached over plain
HTTP), and disconnect. One router per connector, built by `build_router` from the connector's package, oauth and store.

The callback is the only route without the app's sign-in: the provider's browser redirect carries no Accutax AI token.
It trusts only the encrypted, short-lived state that /connect made for the signed-in person, and it only redirects to a
path on this site.
"""
from __future__ import annotations

import logging
from typing import Any, Dict
from urllib.parse import parse_qs, urlencode, urlparse

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import RedirectResponse
from pydantic import BaseModel

from gemini_brain.api.auth import CurrentUser, get_current_user

logger = logging.getLogger("gemini_brain.api.files")


class ConnectBody(BaseModel):
    return_to: str = "/"


class CompleteBody(BaseModel):
    url: str


def build_router(pkg: Any, oauth: Any, store: Any) -> APIRouter:
    key, label = pkg.KEY, pkg.LABEL
    router = APIRouter(prefix=f"/api/v1/{key}", tags=[label])

    def audit(kind: str, **fields: Any) -> None:
        try:
            from gemini_brain.agent import audit as agent_audit
            agent_audit.event(f"{key}_{kind}", **fields)
        except Exception as e:  # noqa: BLE001
            logger.warning("%s audit not written: %s", key, e)

    def redirect_origin() -> str:
        u = urlparse(pkg.redirect_uri() or "")
        return f"{u.scheme}://{u.netloc}" if u.scheme and u.netloc else ""

    def return_base() -> str:
        u = urlparse(pkg.return_url() or "")
        return f"{u.scheme}://{u.netloc}" if u.scheme in ("http", "https") and u.netloc else ""

    def back(path: str, result: str, message: str = "") -> RedirectResponse:
        q = {key: result, **({f"{key}_message": message[:200]} if message else {})}
        sep = "&" if "?" in path else "?"
        return RedirectResponse(url=f"{return_base()}{path}{sep}{urlencode(q)}", status_code=status.HTTP_302_FOUND)

    def account_domain(rec: Dict[str, Any]) -> str:
        return (rec.get("email") or "@").split("@")[-1]

    @router.get("/status", summary=f"Whether {label} is available and connected for this person")
    def file_status(current_user: CurrentUser = Depends(get_current_user)) -> Dict[str, Any]:
        if not pkg.enabled():
            return {"available": False, "connected": False}
        rec = store.load(current_user.user_id)
        return {
            "available": True,
            "connected": rec is not None,
            "email": (rec or {}).get("email"),
            "connected_at": (rec or {}).get("connected_at"),
            "connect_origin": redirect_origin(),
            # The sign-in comes back to another host and then returns to the chat site: no paste step.
            "direct": bool(return_base()),
            "manage_url": oauth.manage_url(rec) if rec else None,
        }

    @router.post("/connect", summary=f"The sign-in link that connects this person's {label}")
    def file_connect(body: ConnectBody, current_user: CurrentUser = Depends(get_current_user)) -> Dict[str, Any]:
        if not pkg.enabled():
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"{label} is not set up on this server")
        audit("connect_started", user_id=current_user.user_id)
        return {"url": oauth.auth_url(current_user.user_id, body.return_to)}

    @router.get("/callback", include_in_schema=False)
    def file_callback(code: str = Query(""), state: str = Query(""), error: str = Query("")) -> RedirectResponse:
        if error or not code:
            return back("/", "cancelled", f"{label} was not connected.")
        try:
            user_id, return_to, rec = oauth.exchange(code, state)
        except oauth.AuthError as e:
            audit("connect_failed", reason=e.message)
            return back("/", "error", e.message)
        except Exception:  # noqa: BLE001
            logger.exception("%s: callback failed", key)
            return back("/", "error", f"{label} could not be connected. Try again.")
        audit("connected", user_id=user_id, account_domain=account_domain(rec))
        return back(return_to, "connected")

    @router.post("/complete", summary=f"Finish connecting {label} with the address the sign-in ended on")
    def file_complete(body: CompleteBody, current_user: CurrentUser = Depends(get_current_user)) -> Dict[str, Any]:
        """For a server reached over plain HTTP: the provider sends the browser back to localhost, where nothing
        answers. The person copies that page's address and pastes it here. The state must be for this person."""
        if not pkg.enabled():
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"{label} is not set up on this server")
        raw = (body.url or "").strip()
        query = urlparse(raw).query if "?" in raw else raw
        params = {k: v[0] for k, v in parse_qs(query).items()}
        if params.get("error"):
            raise HTTPException(status_code=400, detail=f"{label} access was not allowed. Start again and allow reading files.")
        if not params.get("code") or not params.get("state"):
            raise HTTPException(status_code=400, detail="Paste the full address of the page that opened (it contains code=).")
        try:
            _, _, rec = oauth.exchange(params["code"], params["state"], expected_user=current_user.user_id)
        except oauth.AuthError as e:
            audit("connect_failed", user_id=current_user.user_id, reason=e.message)
            raise HTTPException(status_code=400, detail=e.message) from None
        audit("connected", user_id=current_user.user_id, account_domain=account_domain(rec), via="paste")
        return {"connected": True, "email": rec.get("email")}

    @router.post("/disconnect", summary=f"Disconnect this person's {label} (deletes the stored token)")
    def file_disconnect(current_user: CurrentUser = Depends(get_current_user)) -> Dict[str, Any]:
        rec = store.load(current_user.user_id)
        removed = oauth.revoke(current_user.user_id)
        audit("disconnected", user_id=current_user.user_id, had_token=removed)
        return {"connected": False, "manage_url": oauth.manage_url(rec)}

    return router
