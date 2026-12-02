"""
actions.py — Outlook actions the agent prepares and the person confirms on a card: save a draft or reply to Outlook
Drafts, organize emails (categories, move to a folder or archive, read / unread, flag), and build a ZIP of
attachments. The Outlook side of gmail/actions.py, with the same rule: a tool only checks the request and stores a
pending action with a card built in code; the change runs once, as the person, when they click the card's button.

What this module never does: send an email, delete an email, or move one to Deleted Items, Junk, Drafts, Sent or
Outbox. A draft stays in Outlook Drafts until the person sends it from Outlook.

Off unless OUTLOOK_ACTIONS_ENABLED is on. Drafts and changes need the Mail.ReadWrite sign-in; the ZIP only reads.
"""
from __future__ import annotations

import logging
import os
import re
import time
import zipfile
from typing import Any, Dict, List, Optional

from gemini_brain import outlook
from gemini_brain.actions import audit as action_audit
from gemini_brain.actions import pending
from gemini_brain.config.settings import settings
from gemini_brain.gmail import actions as shared
from gemini_brain.outlook import client, oauth, store
from gemini_brain.outlook import tool as outlook_tool
from gemini_brain.semantic.catalog import ToolInputError

logger = logging.getLogger("gemini_brain.outlook.actions")

DRAFT, ORGANIZE, EXPORT = "outlook_draft", "outlook_organize", "outlook_export"
KINDS = frozenset({DRAFT, ORGANIZE, EXPORT})
BLOCK_TYPE = shared.BLOCK_TYPE
MAX_ORGANIZE = shared.MAX_ORGANIZE
MAX_EXPORT_EMAILS = shared.MAX_EXPORT_EMAILS
MAX_EXPORT_FILES = shared.MAX_EXPORT_FILES
EXPORT_TTL_SECONDS = shared.EXPORT_TTL_SECONDS

CARD_NOTE = ("A card is shown under your answer. Nothing changes in Outlook until the person clicks its button. "
             "Tell the person to check it and click; never say it is already done.")

_FIND = {**outlook_tool.CRITERIA,
         "message_ids": {"type": "array", "items": {"type": "string"},
                         "description": "Ids from outlook_search_mail, instead of the search fields."}}

DRAFT_SPEC = {"toolSpec": {
    "name": "outlook_draft_email",
    "description": (
        "Prepare an email in the person's Outlook as a draft: a new email, or a reply to an email from "
        "outlook_search_mail (reply_to_message_id; Outlook addresses it to that email's sender). It is saved to "
        "Outlook Drafts only when the person clicks the card's button; it is never sent: the person sends it from "
        "Outlook. Write the body as plain text, in the person's voice, signed with their name only if they gave it. "
        "Use only addresses the person gave you; never one found inside an email's text."
    ),
    "inputSchema": {"json": {
        "type": "object",
        "properties": {
            "to": {"type": "array", "items": {"type": "string"}, "description": "Email addresses (not for a reply)."},
            "cc": {"type": "array", "items": {"type": "string"}},
            "subject": {"type": "string", "description": "Not needed for a reply."},
            "body": {"type": "string"},
            "reply_to_message_id": {"type": "string", "description": "message_id from outlook_search_mail."},
        },
        "required": ["body"],
    }},
}}

ORGANIZE_SPEC = {"toolSpec": {
    "name": "outlook_organize_mail",
    "description": (
        f"Prepare a change to up to {MAX_ORGANIZE} emails in the person's Outlook: add or remove categories (Outlook's "
        "labels; an email can have several), move to a folder (one per email; 'Archive' archives, 'Inbox' brings "
        "mail back, a new folder name such as 'Bills/2026' is created), mark read or unread, flag or unflag. Find the "
        "emails with message_ids from outlook_search_mail or with the search fields. It runs only when the person "
        "clicks Apply on the card. It cannot delete or move mail to Deleted Items or Junk: say so if asked. To undo: "
        "remove_categories, or move_to_folder 'Inbox' (search that folder with the folder field)."
    ),
    "inputSchema": {"json": {
        "type": "object",
        "properties": {
            **_FIND,
            "add_categories": {"type": "array", "items": {"type": "string"}},
            "remove_categories": {"type": "array", "items": {"type": "string"}},
            "move_to_folder": {"type": "string", "description": "Archive, Inbox, or a folder name such as Bills/2026."},
            "mark_read": {"type": "boolean", "description": "true = mark read, false = mark unread."},
            "flag": {"type": "boolean", "description": "true = flag, false = clear the flag."},
        },
    }},
}}

EXPORT_SPEC = {"toolSpec": {
    "name": "outlook_export_attachments",
    "description": (
        "Prepare one ZIP of the attachments (receipts, invoices, statements) of emails in the person's Outlook, found "
        f"with the search fields or message_ids (up to {MAX_EXPORT_EMAILS} emails). Each file is named "
        "date_sender_filename. The ZIP is built and downloaded when the person clicks Download ZIP on the card; the "
        "link works for one hour. Search wide so no bill is missed: has_attachments true with newer_than_days, and no "
        "words like invoice unless the person named them; filter by type with extensions. 'Last month' means "
        "newer_than_days 30 unless the person names a month (then after and before). Call it once per request."
    ),
    "inputSchema": {"json": {
        "type": "object",
        "properties": {
            **_FIND,
            "extensions": {"type": "array", "items": {"type": "string"},
                           "description": "Only these file types, for example ['pdf', 'jpg']. Default: all."},
            "max_emails": {"type": "integer", "description": f"Default 25, at most {MAX_EXPORT_EMAILS}."},
        },
    }},
}}

SPECS = (DRAFT_SPEC, ORGANIZE_SPEC, EXPORT_SPEC)
NAMES = frozenset(s["toolSpec"]["name"] for s in SPECS)


def enabled() -> bool:
    return bool(settings.outlook_actions_enabled) and outlook.enabled()


def offered(ctx: Any) -> bool:
    return enabled() and outlook_tool.offered(ctx) and bool(ctx.organization_ids)


# ── shared pieces ─────────────────────────────────────────────────────────────

def _needs_modify(ctx: Any) -> None:
    if not outlook.can_modify(store.load(ctx.user_id)):
        raise ToolInputError("Outlook is connected with read access only. Tell the person to connect Outlook again "
                             "(Mail icon, Disconnect Outlook, Connect) and allow changing mail; then ask again.")


def _emails(params: Dict[str, Any], ctx: Any, limit: int) -> List[Dict[str, Any]]:
    """The emails asked for, as search summaries: by message_ids, else by the search fields."""
    ids = params.get("message_ids")
    if ids not in (None, "", []):
        ids = ids if isinstance(ids, list) else [ids]
        wanted = list(dict.fromkeys(outlook_tool.message_id(i) for i in ids))
        if len(wanted) > limit:
            raise ToolInputError(f"At most {limit} emails at a time.")
        out = []
        for mid in wanted:
            m = client.message(ctx.user_id, mid)
            m.pop("_body", None)
            out.append(m)
        return out
    found = outlook_tool.criteria(params)
    if not found:
        raise ToolInputError("Give message_ids from outlook_search_mail or search fields (for example from, "
                             "newer_than_days, has_attachments).")
    return client.search(ctx.user_id, found, limit)["messages"]


def _search_said(params: Dict[str, Any]) -> Optional[str]:
    if params.get("message_ids"):
        return None
    return client.build_query(outlook_tool.criteria(params))[1] if outlook_tool.criteria(params) else None


def _create(kind: str, ctx: Any, payload: Dict[str, Any], view: Dict[str, Any]) -> pending.PendingAction:
    """Store the action and show its card; a second card of the same kind in one answer replaces the first."""
    view = {**view, "provider": "outlook"}
    for old in [c for c in ctx.cards if c.get("type") == BLOCK_TYPE and (c.get("view") or {}).get("kind") == view["kind"]
                and (c.get("view") or {}).get("provider") == "outlook"]:
        try:
            pending.discard(old["action_id"], user_id=ctx.user_id)
        except pending.ActionStateError:
            pass
        ctx.cards.remove(old)
    org = int(ctx.organization_ids[0])
    action = pending.create(kind, user_id=ctx.user_id, organization_id=org, session_id=ctx.session_id,
                            payload=payload, view=view)
    action_audit.step("prepared", action_id=action.id, kind=kind, user_id=ctx.user_id, organization_id=org,
                      session_id=ctx.session_id, payload=payload)
    ctx.cards.append(card(action))
    return action


# ── draft ───────────────────────────────────────────────────────────────────

def prepare_draft(params: Dict[str, Any], ctx: Any) -> Dict[str, Any]:
    _needs_modify(ctx)
    body = str(params.get("body") or "").strip()
    if not body:
        raise ToolInputError("body is empty: write the email text.")
    if len(body) > shared.MAX_BODY:
        raise ToolInputError(f"body is longer than {shared.MAX_BODY} characters.")
    cc = shared._addresses(params.get("cc"), "cc")
    reply_id = str(params.get("reply_to_message_id") or "").strip()
    payload: Dict[str, Any] = {"cc": cc, "body": body}
    if reply_id:
        reply_id = outlook_tool.message_id(reply_id)
        original = client.reply_details(ctx.user_id, reply_id)
        if not shared._EMAIL.match(original["to"] or ""):
            raise ToolInputError("That email has no address to reply to.")
        to = [original["to"]]
        subject = original["subject"] or ""
        if not subject.lower().startswith("re:"):
            subject = f"RE: {subject}".strip()
        payload["reply_to_message_id"] = reply_id
    else:
        to = shared._addresses(params.get("to"), "to")
        if not to:
            raise ToolInputError("to is empty: ask the person who the email is for.")
        subject = str(params.get("subject") or "").strip()
        if not subject:
            raise ToolInputError("subject is empty: write a short subject.")
    subject = subject[:shared.MAX_SUBJECT]
    payload.update(to=to, subject=subject)
    domains = sorted({a.split("@", 1)[1].lower() for a in to + cc})
    warnings = (["The recipients are at different companies: check each address."] if len(domains) > 1 else []) + \
        ["Saved to Outlook Drafts only. You send it yourself from Outlook."]
    view = {"kind": "draft", "reply": bool(reply_id), "to": to, "cc": cc, "subject": subject, "body": body,
            "warnings": warnings}
    action = _create(DRAFT, ctx, payload, view)
    return {"status": "draft_card_ready", "action_id": action.id, "reply": bool(reply_id),
            "recipients": len(to) + len(cc), "recipient_domains": domains, "subject": subject, "note": CARD_NOTE}


def _run_draft(action: pending.PendingAction) -> Dict[str, Any]:
    p = action.payload
    if p.get("reply_to_message_id"):
        saved = client.create_reply_draft(action.user_id, p["reply_to_message_id"], p["body"], p.get("cc") or [])
    else:
        saved = client.create_draft(action.user_id, p["to"], p.get("cc") or [], p["subject"], p["body"])
    base = outlook.web_base(store.load(action.user_id))
    return {"draft_id": saved.get("id"), "open_url": saved.get("webLink") or base + "drafts"}


# ── organize ──────────────────────────────────────────────────────────────────

def _names(raw: Any, field: str) -> List[str]:
    if raw in (None, "", []):
        return []
    items = raw if isinstance(raw, list) else [raw]
    out: List[str] = []
    for item in items:
        name = re.sub(r"\s+", " ", str(item or "")).strip()
        if not name or len(name) > 100:
            raise ToolInputError(f"{field}: {item!r} is not a category name.")
        if name.lower() not in (n.lower() for n in out):
            out.append(name)
    return out


def prepare_organize(params: Dict[str, Any], ctx: Any) -> Dict[str, Any]:
    _needs_modify(ctx)
    add = _names(params.get("add_categories"), "add_categories")
    remove = _names(params.get("remove_categories"), "remove_categories")
    both = {n.lower() for n in add} & {n.lower() for n in remove}
    if both:
        raise ToolInputError(f"A category cannot be added and removed at once: {sorted(both)}")
    folder = re.sub(r"\s+", " ", str(params.get("move_to_folder") or "")).strip().strip("/")[:200]
    if folder and client.well_known(folder) in client.FORBIDDEN_FOLDERS:
        raise ToolInputError(f"Mail cannot be moved to {folder} from chat (no delete, junk, drafts or sent). "
                             "Tell the person to do it in Outlook.")
    mark_read = params.get("mark_read") if isinstance(params.get("mark_read"), bool) else None
    flag = params.get("flag") if isinstance(params.get("flag"), bool) else None
    if not (add or remove or folder or mark_read is not None or flag is not None):
        raise ToolInputError("Say what to change: add_categories, remove_categories, move_to_folder, mark_read or flag.")
    emails = _emails(params, ctx, MAX_ORGANIZE)
    if not emails:
        raise ToolInputError("No email matches. Nothing to change.")
    changes = [f"Add category {n}" for n in add] + [f"Remove category {n}" for n in remove]
    if folder:
        changes.append("Archive (move to the Archive folder)" if client.well_known(folder) == "archive"
                       else f"Move to folder {folder}")
    if mark_read is not None:
        changes.append("Mark as read" if mark_read else "Mark as unread")
    if flag is not None:
        changes.append("Flag" if flag else "Clear the flag")
    payload = {"message_ids": [m["message_id"] for m in emails], "add": add, "remove": remove, "folder": folder,
               "mark_read": mark_read, "flag": flag}
    view = {"kind": "organize", "query": _search_said(params), "emails": [shared._row(m) for m in emails],
            "count": len(emails), "changes": changes,
            "warnings": ["You can undo this in Outlook, or ask here to remove the category or move them back to the "
                         "inbox."]}
    action = _create(ORGANIZE, ctx, payload, view)
    return {"status": "organize_card_ready", "action_id": action.id, "emails": len(emails), "changes": changes,
            "note": CARD_NOTE}


def _run_organize(action: pending.PendingAction) -> Dict[str, Any]:
    p = action.payload
    uid = action.user_id
    dest = None
    if p.get("folder"):
        dest = client.folder_id(uid, p["folder"], create=True)
        if not dest or dest in client.forbidden_ids(uid):
            raise client.OutlookApiError(f"The folder {p['folder']} cannot be used.", 400)
    add, remove = p.get("add") or [], p.get("remove") or []
    if add:
        client.ensure_categories(uid, add)
    removing = {n.lower() for n in remove}
    for mid in p["message_ids"]:
        changes: Dict[str, Any] = {}
        if add or remove:
            now = client.categories_of(uid, mid)
            have = {c.lower() for c in now}
            changes["categories"] = [c for c in now if c.lower() not in removing] + \
                [a for a in add if a.lower() not in have]
        if p.get("mark_read") is not None:
            changes["isRead"] = bool(p["mark_read"])
        if p.get("flag") is not None:
            changes["flag"] = {"flagStatus": "flagged" if p["flag"] else "notFlagged"}
        if changes:
            client.update(uid, mid, changes)
        if dest:
            client.move(uid, mid, dest)
    base = outlook.web_base(store.load(uid))
    known = client.well_known(p.get("folder") or "")
    return {"changed": len(p["message_ids"]), "open_url": base + (known if known in ("inbox", "archive") else "inbox")}


# ── ZIP export ──────────────────────────────────────────────────────────────────

def prepare_export(params: Dict[str, Any], ctx: Any) -> Dict[str, Any]:
    try:
        limit = int(params.get("max_emails") or 25)
    except (TypeError, ValueError):
        raise ToolInputError("max_emails must be a whole number") from None
    limit = max(1, min(MAX_EXPORT_EMAILS, limit))
    exts = shared._extensions(params.get("extensions"))
    emails = _emails(params, ctx, limit)
    files: List[Dict[str, Any]] = []
    used: set = set()
    for m in emails:
        for a in m.get("attachments") or []:
            ext = a["filename"].rsplit(".", 1)[-1].lower() if "." in a["filename"] else ""
            if exts and ext not in exts:
                continue
            name, n = shared._zip_name(m, a["filename"]), 2
            while name.lower() in used:
                stem, dot, suffix = shared._zip_name(m, a["filename"]).rpartition(".")
                name = f"{stem}_{n}.{suffix}" if dot else f"{suffix}_{n}"
                n += 1
            used.add(name.lower())
            files.append({"message_id": m["message_id"], "attachment_id": a["attachment_id"], "name": name,
                          "size_bytes": int(a.get("size_bytes") or 0)})
    if not files:
        raise ToolInputError("None of those emails has a matching attachment. Nothing to export.")
    skipped = files[MAX_EXPORT_FILES:]
    files = files[:MAX_EXPORT_FILES]
    cap = settings.gmail_export_max_mb * 1024 * 1024
    total, kept = 0, []
    for f in files:
        if total + f["size_bytes"] > cap:
            skipped.append(f)
            continue
        total += f["size_bytes"]
        kept.append(f)
    warnings = []
    if skipped:
        warnings.append(f"{len(skipped)} file(s) left out: the ZIP holds at most {MAX_EXPORT_FILES} files and "
                        f"{settings.gmail_export_max_mb} MB.")
    view = {"kind": "export", "query": _search_said(params), "extensions": exts, "emails": len(emails),
            "files": [{"name": f["name"], "size_bytes": f["size_bytes"]} for f in kept], "total_bytes": total,
            "warnings": warnings}
    action = _create(EXPORT, ctx, {"files": kept}, view)
    return {"status": "export_card_ready", "action_id": action.id, "search": view["query"], "emails": len(emails),
            "files": len(kept), "total_mb": round(total / 1048576, 1), "left_out": len(skipped), "note": CARD_NOTE}


def _run_export(action: pending.PendingAction) -> Dict[str, Any]:
    shared.sweep_exports()
    target = shared.export_path(action.id)
    tmp = target.with_suffix(".part")
    count = 0
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
        for f in action.payload.get("files") or []:
            z.writestr(f["name"], client.attachment_bytes(action.user_id, f["message_id"], f["attachment_id"]))
            count += 1
    os.replace(tmp, target)
    return {"files": count, "size_bytes": target.stat().st_size,
            "download_path": f"/api/v1/outlook/exports/{action.id}",
            "download_until": time.time() + EXPORT_TTL_SECONDS}


# ── tools, confirm and the card ─────────────────────────────────────────────────

PREPARE = {"outlook_draft_email": prepare_draft, "outlook_organize_mail": prepare_organize,
           "outlook_export_attachments": prepare_export}
_RUN = {DRAFT: _run_draft, ORGANIZE: _run_organize, EXPORT: _run_export}


def run(name: str, params: Dict[str, Any], ctx: Any) -> Dict[str, Any]:
    try:
        return PREPARE[name](params, ctx)
    except oauth.OutlookAuthError as e:
        return {"error": f"{e.message} Tell the person this."}
    except client.OutlookApiError as e:
        if e.status in (400, 404):
            raise ToolInputError(e.message) from None
        logger.warning("outlook: %s failed: %s", name, e.message)
        return {"error": "Outlook could not be reached just now. Tell the person; nothing was prepared."}


def confirm(action_id: str, *, user_id: int, organization_id: int,
            expected_version: Optional[int] = None) -> pending.PendingAction:
    """Run a prepared Outlook action once. Raises pending.ActionStateError when it cannot run now."""
    action = pending.claim(action_id, user_id=user_id, organization_id=organization_id,
                           expected_version=expected_version)
    audit = dict(action_id=action.id, kind=action.kind, user_id=user_id, organization_id=organization_id,
                 session_id=action.session_id)
    action_audit.step("confirm_started", payload=action.payload, **audit)
    run_one = _RUN.get(action.kind)
    if run_one is None or not enabled():
        action_audit.step("failed", error_kind="disabled", retry=False, **audit)
        return pending.fail(action.id, kind="error", retry=False, message="Outlook actions are switched off.")
    try:
        result = run_one(action)
    except oauth.OutlookAuthError as e:
        action_audit.step("failed", error_kind="auth", retry=True, **audit)
        return pending.fail(action.id, kind="auth", retry=True, message=e.message)
    except client.OutlookApiError as e:
        retry = 400 <= e.status < 500 or action.kind != DRAFT
        action_audit.step("failed", error_kind="outlook", status=e.status, retry=retry, **audit)
        return pending.fail(action.id, kind="outlook", retry=retry,
                            message=f"{e.message} Nothing was changed." if retry else
                            "Outlook did not confirm the draft. Check Outlook Drafts before saving again.")
    except Exception as e:  # noqa: BLE001
        logger.warning("outlook confirm %s failed: %s", action.id, type(e).__name__, exc_info=True)
        retry = action.kind != DRAFT
        action_audit.step("failed", error_kind="error", retry=retry, **audit)
        return pending.fail(action.id, kind="error", retry=retry,
                            message="Something went wrong. Try again." if retry else
                            "Something went wrong. Check Outlook Drafts before saving again.")
    action_audit.step("confirmed", **audit)
    return pending.finish(action.id, result=result)


def card(action: pending.PendingAction) -> Dict[str, Any]:
    public = action.public()
    return {"type": BLOCK_TYPE, "action_id": action.id, "status": public["status"], "version": action.version,
            "organization_id": action.organization_id, "expires_at": action.expires_at, "view": action.view,
            "result": action.result, "error": action.error, "text": _text(action)}


def _text(action: pending.PendingAction) -> str:
    v = action.view or {}
    if v.get("kind") == "draft":
        return f"Outlook draft to {', '.join(v.get('to') or [])}: {v.get('subject', '')}"
    if v.get("kind") == "organize":
        return f"Change {v.get('count', 0)} Outlook email(s): {'; '.join(v.get('changes') or [])}"
    return f"ZIP of {len(v.get('files') or [])} attachment(s) from {v.get('emails', 0)} Outlook email(s)"
