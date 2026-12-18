"""
library_routes.py — "AI Artifacts": everything the AI made or found for a person, and the files they gave it.

GET  /api/v1/library        every item, newest first: reports and their files, files attached in chat, bot findings
                            and bot run digests, with counts for the page's tabs.
POST /api/v1/library/prefs  pin or archive one item (kept per person on disk, next to the report files).

Read-only over the existing stores (artifacts/store.py, uploads/store.py, bots/store.py): nothing is copied, so an
item disappears when its source does. Each source is read on its own; one failing leaves the others listed and is
named in `errors`.
"""
from __future__ import annotations

import datetime as dt
import json
import logging
import os
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field

from gemini_brain.api.auth import CurrentUser, get_current_user

logger = logging.getLogger("gemini_brain.api.library")

router = APIRouter(prefix="/api/v1/library", tags=["Library"])

_prefs_lock = threading.Lock()


def _iso(ts: Optional[float]) -> Optional[str]:
    return dt.datetime.fromtimestamp(ts, tz=dt.timezone.utc).isoformat() if ts else None


def _first_sentence(text: str, limit: int = 220) -> str:
    text = " ".join(str(text or "").split())
    for stop in (". ", "! ", "? "):
        i = text.find(stop)
        if 0 < i < limit:
            return text[: i + 1]
    return text if len(text) <= limit else text[:limit].rsplit(" ", 1)[0] + "…"


# ── sources ──────────────────────────────────────────────────────────────────

def _reports(user_id: int) -> List[Dict[str, Any]]:
    """One item per report: the formats made from one spec in one chat are grouped together."""
    from gemini_brain.artifacts import store

    now = dt.datetime.now(dt.timezone.utc).timestamp()
    groups: Dict[tuple, Dict[str, Any]] = {}
    for rec, spec in store.list_for_user(user_id):
        spec = spec or {}
        key = (rec.session_id or "", spec.get("generated_at") or rec.regenerated_from or rec.id)
        live = rec.purged_at is None and rec.expires_at > now and os.path.exists(rec.path)
        fmt = {"id": rec.id, "format": (rec.fmt or "").lower(), "filename": rec.filename, "size_bytes": rec.size_bytes,
               "available": live, "regenerable": (not live) and bool(spec)}
        item = groups.get(key)
        if item is None:
            charts = spec.get("charts") or []
            item = groups[key] = {
                "key": f"report:{rec.id}",
                "type": "analysis" if charts and not spec.get("tables") else "report",
                "source": "ai",
                "title": spec.get("title") or Path(rec.filename).stem.replace("-", " ").capitalize(),
                "summary": _first_sentence(spec.get("insight") or ""),
                "entity": spec.get("entity") or "",
                "organization_id": rec.organization_id,
                "session_id": rec.session_id,
                "created_at": _iso(rec.created_at),
                "files": [],
                "status": "ready",
            }
        if not any(f["format"] == fmt["format"] for f in item["files"]):
            item["files"].append(fmt)
    for item in groups.values():
        if not any(f["available"] for f in item["files"]):
            item["status"] = "expired" if any(f["regenerable"] for f in item["files"]) else "gone"
        item["files"].sort(key=lambda f: ["pdf", "xlsx", "docx", "pptx", "csv", "md"].index(f["format"])
                           if f["format"] in ("pdf", "xlsx", "docx", "pptx", "csv", "md") else 9)
    return [i for i in groups.values() if i["status"] != "gone"]


def _uploads(user_id: int) -> List[Dict[str, Any]]:
    from gemini_brain.uploads import store

    out = []
    for r in store.list_for_user(user_id):
        if not r.attached_at:  # a draft never sent with a question is not the person's file yet
            continue
        problems = list(r.problems or [])
        out.append({
            "key": f"file:{r.id}",
            "type": "file",
            "source": "me",
            "title": r.filename,
            "summary": r.summary or "",
            "document_type": r.document_type or "",
            "kind": r.kind,
            "problems": problems,
            "upload_id": r.id,
            "size_bytes": r.size_bytes,
            "pages": r.pages,
            "organization_id": (r.organization_ids or [None])[0],
            "session_id": r.session_id,
            "created_at": _iso(r.created_at),
            "status": "failed" if r.status == "failed" else "needs_review" if problems or r.checks_failed else (
                "ready" if r.status == "ready" else "reading"),
        })
    return out


def _bots(user_id: int) -> List[Dict[str, Any]]:
    from gemini_brain.bots import store

    inbox = store.get_inbox(owner_user_id=user_id)
    out: List[Dict[str, Any]] = []
    for f in inbox.get("findings") or []:
        if f.get("state") not in ("new", "seen", "dismissed"):
            continue
        detail = f.get("detail") or {}
        out.append({
            "key": f"finding:{f.get('bot_id')}:{f.get('key')}",
            "type": "finding",
            "source": "ai",
            "title": detail.get("title") or f.get("rule_text") or f.get("rule") or "Finding",
            "summary": detail.get("summary") or detail.get("message") or f.get("rule_text") or "",
            "bot_id": f.get("bot_id"),
            "bot_name": f.get("bot_name"),
            "amount": f.get("at_stake") or f.get("amount"),
            "currency": f.get("currency") or "AED",
            "organization_id": f.get("org_id"),
            "created_at": f.get("found_at") or f.get("updated_at"),
            "bills": [{"number": b.get("number") or b.get("document_number"), "url": b.get("url")}
                      for b in (detail.get("bills") or [])][:10],
            "status": "dismissed" if f.get("state") == "dismissed" else "needs_decision",
        })
    for r in inbox.get("runs") or []:
        summary = r.get("summary") or {}
        headline = summary.get("headline")
        if not headline:
            continue
        day = (r.get("started_at") or "")[:10]
        out.append({
            "key": f"digest:{r.get('id')}",
            "type": "digest",
            "source": "ai",
            "title": f"{r.get('bot_name') or 'Bot'} digest",
            "summary": headline,
            "bot_id": r.get("bot_id"),
            "bot_name": r.get("bot_name"),
            "period": summary.get("period"),
            "created_at": r.get("finished_at") or r.get("started_at"),
            "day": day,
            "status": "ready" if r.get("status") == "ok" else "failed",
        })
    return out


# ── pins and archive ─────────────────────────────────────────────────────────

def _prefs_path(user_id: int) -> Path:
    from gemini_brain.artifacts import store

    d = store._dir() / "library-prefs"
    d.mkdir(parents=True, exist_ok=True)
    return d / f"{int(user_id)}.json"


def _read_prefs(user_id: int) -> Dict[str, Dict[str, bool]]:
    try:
        raw = json.loads(_prefs_path(user_id).read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else {}
    except FileNotFoundError:
        return {}
    except Exception as e:  # noqa: BLE001 - lose the pins rather than the page
        logger.warning("library prefs unreadable for %s: %s", user_id, e)
        return {}


def build(user_id: int) -> Dict[str, Any]:
    items: List[Dict[str, Any]] = []
    errors: List[str] = []
    for name, fn in (("reports", _reports), ("files", _uploads), ("bots", _bots)):
        try:
            items.extend(fn(user_id))
        except Exception as e:  # noqa: BLE001 - the other sources still list
            logger.warning("library %s failed for %s: %s", name, user_id, e, exc_info=True)
            errors.append(name)
    prefs = _read_prefs(user_id)
    for it in items:
        p = prefs.get(it["key"]) or {}
        if p.get("title"):
            it["original_title"] = it["title"]
            it["title"] = p["title"]
        it["pinned"] = bool(p.get("pinned"))
        it["archived"] = bool(p.get("archived"))
        it["needs_you"] = it["status"] in ("needs_decision", "needs_review", "failed")
    items.sort(key=lambda i: i.get("created_at") or "", reverse=True)
    live = [i for i in items if not i["archived"]]
    counts = {
        "all": len(live),
        "ai": sum(1 for i in live if i["source"] == "ai"),
        "me": sum(1 for i in live if i["source"] == "me"),
        "needs_you": sum(1 for i in live if i["needs_you"]),
        "archived": len(items) - len(live),
    }
    return {"items": items, "counts": counts, "errors": errors}


@router.get("", summary="Everything the AI made or found for this person, and the files they gave it")
def library(current_user: CurrentUser = Depends(get_current_user)) -> Dict[str, Any]:
    return build(int(current_user.user_id))


class PrefsBody(BaseModel):
    key: str = Field(..., min_length=3, max_length=200)
    pinned: Optional[bool] = None
    archived: Optional[bool] = None
    #: A name of the person's own for the item; "" goes back to the name it was made with.
    title: Optional[str] = Field(None, max_length=120)


@router.post("/prefs", summary="Pin or archive one library item")
def set_prefs(body: PrefsBody, current_user: CurrentUser = Depends(get_current_user)) -> Dict[str, Any]:
    uid = int(current_user.user_id)
    with _prefs_lock:
        prefs = _read_prefs(uid)
        p = dict(prefs.get(body.key) or {})
        if body.pinned is not None:
            p["pinned"] = body.pinned
        if body.archived is not None:
            p["archived"] = body.archived
        if body.title is not None:
            p["title"] = " ".join(body.title.split())
        prefs[body.key] = {k: v for k, v in p.items() if v}
        if not prefs[body.key]:
            prefs.pop(body.key)
        path = _prefs_path(uid)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(prefs), encoding="utf-8")
        os.replace(tmp, path)
    return {"key": body.key, **(prefs.get(body.key) or {})}


@router.get("/reports/{artifact_id}", summary="The report behind one library card, for its preview")
def report_spec(artifact_id: str, current_user: CurrentUser = Depends(get_current_user)) -> Dict[str, Any]:
    """The validated spec a report file was made from (kept after the file expires), for its owner only."""
    from gemini_brain.artifacts import store

    rec = store._load_meta(artifact_id)
    if rec is None or int(rec.user_id) != int(current_user.user_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Report not found.")
    got = store.get_spec(artifact_id)
    if not got:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="This report is no longer kept.")
    return got[1]


@router.delete("/items", summary="Delete one library item for good (a report and all its files, or an attached file)")
def delete_item(key: str, current_user: CurrentUser = Depends(get_current_user)) -> Dict[str, Any]:
    """`report:<id>` deletes every format made from that report; `file:<id>` deletes the attached file (it also leaves
    its chat). Findings and digests belong to the bots and are dismissed there, not deleted here."""
    uid = int(current_user.user_id)
    kind, _, ident = key.partition(":")
    if kind == "report":
        from gemini_brain.artifacts import store

        item = next((i for i in _reports(uid) if i["key"] == key), None)
        if item is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Report not found.")
        deleted = store.delete_for_user([f["id"] for f in item["files"]], uid)
    elif kind == "file":
        from gemini_brain.uploads import store

        rec = store.get(ident)
        if rec is None or int(rec.user_id) != uid:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="File not found.")
        deleted = int(store.delete(ident, user_id=uid, reason="deleted from library"))
    else:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                            detail="Only reports and attached files can be deleted here.")
    with _prefs_lock:
        prefs = _read_prefs(uid)
        if prefs.pop(key, None) is not None:
            path = _prefs_path(uid)
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps(prefs), encoding="utf-8")
            os.replace(tmp, path)
    return {"key": key, "deleted": deleted}
