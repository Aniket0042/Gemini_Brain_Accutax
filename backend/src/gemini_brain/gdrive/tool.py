"""
tool.py — The agent's Google Drive tools: drive_search_files and drive_read_file (read only).

A file is read by the same reader as a file attached in chat (files/reading.py): a bill comes back as supplier, number,
date, totals and lines; a spreadsheet or Word file as text. Google Docs, Sheets and Slides are exported first. Offered
only to a person who connected their own Drive, never to an outside AI host. The model sees short file ids (gd_…),
never Drive ids. A folder's file_id passed as folder_id searches inside that folder.
"""
from __future__ import annotations

import logging
from typing import Any, Dict

from gemini_brain.files import DEFAULT_RESULTS, FILE_TYPES, MAX_READ_PER_CALL, MAX_RESULTS, UNTRUSTED
from gemini_brain.files import reading
from gemini_brain.gdrive import client, oauth, store
from gemini_brain.semantic.catalog import ToolInputError

logger = logging.getLogger("gemini_brain.gdrive.tool")

SEARCH_SPEC = {"toolSpec": {
    "name": "drive_search_files",
    "description": (
        "Search the person's own connected Google Drive for files and folders (read only). Give the words to find in "
        "the file name or text, and optionally the kind of file, how recently it changed, or a folder_id to search "
        "inside (a folder's file_id from an earlier search; find folders with file_type folder). With no words it "
        "lists the newest files. Returns each file's file_id, name, kind, size, modified date and folder. Use "
        "drive_read_file to open one. Use the drive_* tools for Google Drive, never for SharePoint or OneDrive. "
        "You cannot download, zip, send, move or share files; if asked, say so in one sentence and offer to list, "
        "read or check them instead."
    ),
    "inputSchema": {"json": {
        "type": "object",
        "properties": {
            "text": {"type": "string", "description": "Words to find in file names and content."},
            "file_type": {"type": "string", "enum": list(FILE_TYPES)},
            "folder_id": {"type": "string", "description": "A folder's file_id: only files directly inside it."},
            "newer_than_days": {"type": "integer", "description": "Changed in the last N days ('last month' = 30)."},
            "after": {"type": "string", "description": "Changed on or after this date, YYYY-MM-DD."},
            "max_results": {"type": "integer", "description": f"Default {DEFAULT_RESULTS}, at most {MAX_RESULTS}."},
        },
    }},
}}

READ_SPEC = {"toolSpec": {
    "name": "drive_read_file",
    "description": (
        "Read Google Drive files (PDF, image, Word, Excel, CSV, or a Google Doc, Sheet or Slides file) the way a file "
        "attached in chat is read: for a bill, the supplier, number, date, due date, totals, VAT and lines; for a "
        f"statement, its lines. Give file_ids from drive_search_files (up to {MAX_READ_PER_CALL} per call; each file "
        "is its own document). For the total of several bills copy 'combined'; never add them up yourself. Files "
        "left unread are listed in not_read: call again for those."
    ),
    "inputSchema": {"json": {
        "type": "object",
        "properties": {"file_ids": {"type": "array", "items": {"type": "string"}}},
        "required": ["file_ids"],
    }},
}}

SPECS = (SEARCH_SPEC, READ_SPEC)
NAMES = frozenset(s["toolSpec"]["name"] for s in SPECS)


def offered(ctx: Any) -> bool:
    from gemini_brain import gdrive
    return gdrive.enabled() and ctx.user_id is not None and not ctx.compact_law and store.connected(ctx.user_id)


def _count(params: Dict[str, Any]) -> int:
    try:
        n = int(params.get("max_results") or DEFAULT_RESULTS)
    except (TypeError, ValueError):
        raise ToolInputError("max_results must be a whole number") from None
    return max(1, min(MAX_RESULTS, n))


def search(params: Dict[str, Any], ctx: Any) -> Dict[str, Any]:
    criteria = {k: params.get(k) for k in ("text", "file_type", "newer_than_days", "after")
                if params.get(k) not in (None, "")}
    if params.get("folder_id"):
        ref = store.ids.resolve(ctx.user_id, params.get("folder_id"))
        if not ref.get("f"):
            raise ToolInputError("That folder_id is a file, not a folder. Use drive_read_file to open it.")
        criteria.update(folder_id=ref["id"], folder_name=ref.get("name"))
    found = client.search(ctx.user_id, criteria, _count(params))
    files = store.ids.attach(ctx.user_id, found["files"])
    return {"search": found["description"], "count": len(files), "files": files, "untrusted": UNTRUSTED}


def read_file(params: Dict[str, Any], ctx: Any) -> Dict[str, Any]:
    return reading.read_files(params, ctx, store.ids, client.download)


RUNNERS = {"drive_search_files": search, "drive_read_file": read_file}


def run(name: str, params: Dict[str, Any], ctx: Any) -> Dict[str, Any]:
    try:
        return RUNNERS[name](params, ctx)
    except oauth.AuthError as e:
        return {"error": f"{e.message} Tell the person this."}
    except client.ApiError as e:
        if e.status in (400, 404):
            raise ToolInputError(e.message) from None
        logger.warning("gdrive: %s failed: %s", name, e.message)
        return {"error": "Google Drive could not be reached just now. Tell the person; never guess what the files hold."}
