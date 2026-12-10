"""
save.py — Save a report the assistant made in chat to the person's own SharePoint, OneDrive or Google Drive.

The tool only checks the request and stores a pending action with a card built in code. The upload runs once, as the
person, when they click the card's button. It creates a new file: it never replaces, moves, shares or deletes anything.

Where it goes: always a folder "Accutax AI Reports", so the person is never asked. Google Drive: in My Drive (the
drive.file scope sees only files the app made, so an existing folder cannot be used anyway). SharePoint / OneDrive: at
the top of the person's own OneDrive.

Off unless FILE_SAVE_ENABLED is on and the person connected the store with the write permission.
"""
from __future__ import annotations

import datetime as dt
import logging
import re
import time
from typing import Any, Dict, List, Optional

from gemini_brain.actions import audit as action_audit
from gemini_brain.actions import pending
from gemini_brain.artifacts import store as artifact_store
from gemini_brain.config.settings import settings
from gemini_brain.semantic.catalog import ToolInputError

logger = logging.getLogger("gemini_brain.files.save")

KIND = "file_save"
NAME = "files_save_report"
BLOCK_TYPE = "mail_action"      # the card the mail actions use; view.kind "save" is drawn for this
CARD_NOTE = ("A card is shown under your answer. Nothing is saved until the person clicks its button. "
             "Tell the person to check it and click; never say it is already saved.")
STORE_WORDS = {"sharepoint": "SharePoint / OneDrive", "gdrive": "Google Drive"}
FOLDER_NAME = "Accutax AI Reports"


def enabled() -> bool:
    return bool(settings.file_save_enabled)


def _writable(store: str, user_id: Any) -> bool:
    if store == "sharepoint":
        from gemini_brain import sharepoint
        from gemini_brain.sharepoint import store as st
        return sharepoint.can_write(st.load(user_id))
    from gemini_brain import gdrive
    from gemini_brain.gdrive import store as st
    return gdrive.can_write(st.load(user_id))


def stores_for(ctx: Any) -> List[str]:
    """The connected stores, when saving is switched on. A store with read-only access is still listed: the tool then
    tells the person to reconnect, instead of vanishing and leaving the model to guess."""
    if not enabled():
        return []
    from gemini_brain.files import actions_tool
    return actions_tool._stores_for(ctx)


def offered(ctx: Any) -> bool:
    return bool(ctx.organization_ids) and bool(stores_for(ctx))


def spec(ctx: Any) -> Dict[str, Any]:
    stores = stores_for(ctx)
    where = " or ".join(STORE_WORDS[s] for s in stores)
    return {"toolSpec": {
        "name": NAME,
        "description": (
            f"Call this whenever the person asks to save, upload or put a file from this chat (a report, an Excel or PDF) "
            f"into their {where}. The file is already known (the newest one made in this chat): never search for it, "
            "read it or re-run a check first, and never ask which store the file is 'in'. store: 'gdrive' is Google "
            "Drive; 'sharepoint' is SharePoint or OneDrive. When the person named the place, call at once. If they "
            "named none and more than one is connected, ask once. The file always goes in a folder 'Accutax AI "
            "Reports' (made on the first save): never ask which folder, and say so if they name another. It is saved "
            "only when the person clicks the card's button. It makes a new file; nothing is replaced or deleted. "
            "By default it saves the newest file made in this chat; pass artifact_id to choose another. If no file was "
            "made yet, make the report first."
        ),
        "inputSchema": {"json": {
            "type": "object",
            "properties": {
                "store": {"type": "string", "enum": stores, "description": "Where to save."},
                "artifact_id": {"type": "string", "description": "A file made in this chat. Default: the newest."},
            },
            "required": [] if len(stores) == 1 else ["store"],
        }},
    }}


_ALIASES = {"gdrive": "gdrive", "google drive": "gdrive", "googledrive": "gdrive", "google": "gdrive", "drive": "gdrive",
            "g drive": "gdrive", "sharepoint": "sharepoint", "share point": "sharepoint", "onedrive": "sharepoint",
            "one drive": "sharepoint", "sharepoint/onedrive": "sharepoint", "sharepoint / onedrive": "sharepoint"}


def _store(params: Dict[str, Any], ctx: Any) -> str:
    """The store asked for (a few spellings accepted); the only connected one when none is named."""
    have = stores_for(ctx)
    raw = str(params.get("store") or "").strip().lower()
    store = _ALIASES.get(raw, raw)
    if not store and len(have) == 1:
        return have[0]
    if store not in have:
        if not store:
            raise ToolInputError("Ask the person once: Google Drive or SharePoint / OneDrive? Then call again.")
        raise ToolInputError("store must be one of: " + ", ".join(have))
    return store


def _artifact(params: Dict[str, Any], ctx: Any) -> Any:
    wanted = str(params.get("artifact_id") or "").strip()
    if wanted:
        rec = artifact_store.get(wanted)
        if rec is None or int(rec.user_id) != int(ctx.user_id):
            raise ToolInputError("That file was not found, or it expired. Make the report again.")
        return rec
    mine = artifact_store.list_for_session(ctx.user_id, ctx.session_id)
    if not mine:
        raise ToolInputError("No file was made in this chat yet (or it expired). Make the report first, then save it.")
    return mine[0]


def save_name(rec: Any) -> str:
    """The file name to save under. A name made from a vague request ('pdf-of-that.pdf') becomes a dated one."""
    name = str(rec.filename or "report")
    stem, dot, ext = name.rpartition(".")
    if not dot:
        stem, ext = name, ""
    if re.search(r"(^|[-_ ])(that|it|this|those)([-_ .]|$)", stem, re.IGNORECASE):
        day = dt.datetime.fromtimestamp(float(rec.created_at or time.time()), dt.timezone.utc).strftime("%Y-%m-%d")
        return f"Accutax_report_{day}" + (f".{ext}" if ext else "")
    return name


def prepare(params: Dict[str, Any], ctx: Any) -> Dict[str, Any]:
    store = _store(params, ctx)
    if not _writable(store, ctx.user_id):
        raise ToolInputError(f"{STORE_WORDS[store]} is connected with read access only. Tell the person to disconnect "
                             f"{STORE_WORDS[store]} (folder icon) and connect it again, and allow saving files; then ask again.")
    rec = _artifact(params, ctx)
    warnings = []
    if params.get("folder_id"):
        warnings.append("Files are always saved in the folder 'Accutax AI Reports'.")
    org = int(rec.organization_id or ctx.organization_ids[0])
    name = save_name(rec)
    view = {"kind": "save", "provider": store, "store_label": STORE_WORDS[store], "file_name": name,
            "size_bytes": int(rec.size_bytes or 0), "folder": FOLDER_NAME, "warnings": warnings}
    payload = {"store": store, "artifact_id": rec.id, "name": name}
    for old in [c for c in ctx.cards if c.get("type") == BLOCK_TYPE and (c.get("view") or {}).get("kind") == "save"]:
        try:
            pending.discard(old["action_id"], user_id=ctx.user_id)
        except pending.ActionStateError:
            pass
        ctx.cards.remove(old)
    action = pending.create(KIND, user_id=ctx.user_id, organization_id=org, session_id=ctx.session_id,
                            payload=payload, view=view)
    action_audit.step("prepared", action_id=action.id, kind=KIND, user_id=ctx.user_id, organization_id=org,
                      session_id=ctx.session_id, payload={"store": store, "artifact_id": rec.id})
    ctx.cards.append(card(action))
    return {"status": "save_card_ready", "action_id": action.id, "file": name, "where": STORE_WORDS[store],
            "folder": FOLDER_NAME, "warnings": warnings, "note": CARD_NOTE}


def run(name: str, params: Dict[str, Any], ctx: Any) -> Dict[str, Any]:
    return prepare(params, ctx)


# ── the click ─────────────────────────────────────────────────────────────────

def _upload(action: pending.PendingAction) -> Dict[str, Any]:
    p = action.payload
    rec = artifact_store.get(p.get("artifact_id") or "")
    if rec is None or int(rec.user_id) != int(action.user_id):
        raise ToolInputError("The file expired. Make the report again, then save it.")
    content = artifact_store.read_content(rec)
    name = p.get("name") or save_name(rec)
    if p["store"] == "sharepoint":
        from gemini_brain.sharepoint import upload as up
        ref = up.default_folder(action.user_id)
        got = up.upload(action.user_id, ref, name, content, rec.mime)
        return {"name": got["name"], "open_url": got["web_url"] or ref.get("web") or "", "folder": ref.get("name")}
    from gemini_brain.gdrive import upload as up
    folder = up.ensure_folder(action.user_id)
    got = up.upload(action.user_id, name, content, rec.mime, folder["id"])
    return {"name": got.get("name") or name, "open_url": got.get("webViewLink") or folder.get("webViewLink") or "",
            "folder": up.FOLDER_NAME}


def confirm(action_id: str, *, user_id: int, organization_id: int,
            expected_version: Optional[int] = None) -> pending.PendingAction:
    """Save the file once. Raises pending.ActionStateError when it cannot run now."""
    action = pending.claim(action_id, user_id=user_id, organization_id=organization_id,
                           expected_version=expected_version)
    audit = dict(action_id=action.id, kind=action.kind, user_id=user_id, organization_id=organization_id,
                 session_id=action.session_id)
    action_audit.step("confirm_started", payload={"store": action.payload.get("store")}, **audit)
    if not enabled():
        action_audit.step("failed", error_kind="disabled", retry=False, **audit)
        return pending.fail(action.id, kind="error", retry=False, message="Saving files is switched off.")
    try:
        result = _upload(action)
    except ToolInputError as e:
        action_audit.step("failed", error_kind="input", retry=False, **audit)
        return pending.fail(action.id, kind="error", retry=False, message=str(e))
    except Exception as e:  # noqa: BLE001 - auth and API errors of both stores carry a .message for the person
        message = getattr(e, "message", None)
        logger.warning("file save %s failed: %s", action.id, type(e).__name__, exc_info=message is None)
        action_audit.step("failed", error_kind=type(e).__name__, retry=True, **audit)
        # An upload that failed part way created nothing visible, so trying again is safe.
        return pending.fail(action.id, kind="error", retry=True,
                            message=(message + " Nothing was saved.") if message else "Something went wrong. Try again.")
    action_audit.step("confirmed", **audit)
    return pending.finish(action.id, result=result)


def card(action: pending.PendingAction) -> Dict[str, Any]:
    public = action.public()
    v = action.view or {}
    return {"type": BLOCK_TYPE, "action_id": action.id, "status": public["status"], "version": action.version,
            "organization_id": action.organization_id, "expires_at": action.expires_at, "view": action.view,
            "result": action.result, "error": action.error,
            "text": f"Save {v.get('file_name', 'file')} to {v.get('store_label', 'your files')}"}
