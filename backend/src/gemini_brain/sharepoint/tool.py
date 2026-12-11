"""
tool.py — The agent's SharePoint tools: sharepoint_search_files, sharepoint_list_folder and sharepoint_read_file
(read only). They cover SharePoint sites and the person's OneDrive.

A file is read by the same reader as a file attached in chat (files/reading.py): a bill comes back as supplier, number,
date, totals and lines; a spreadsheet or Word file as text. Offered only to a person who connected their own account,
never to an outside AI host. The model sees short file ids (sp_…), never Graph ids.
"""
from __future__ import annotations

import logging
from typing import Any, Dict

from gemini_brain.files import DEFAULT_RESULTS, FILE_TYPES, MAX_READ_PER_CALL, MAX_RESULTS, UNTRUSTED
from gemini_brain.files import reading
from gemini_brain.semantic.catalog import ToolInputError
from gemini_brain.sharepoint import client, oauth, store

logger = logging.getLogger("gemini_brain.sharepoint.tool")

SEARCH_SPEC = {"toolSpec": {
    "name": "sharepoint_search_files",
    "description": (
        "Search the person's own connected SharePoint sites and OneDrive for files (read only). Give the words to "
        "find in the file name or text, and optionally the kind of file and how recently it changed. Returns each "
        "file's file_id, name, kind, size, modified date and the folder it is in. Use sharepoint_read_file to open "
        "one. Use the sharepoint_* tools for SharePoint and OneDrive, never for Google Drive. "
        "You cannot download, zip, send, move or share files; if asked, say so in one sentence and offer to list, "
        "read or check them instead."
    ),
    "inputSchema": {"json": {
        "type": "object",
        "properties": {
            "text": {"type": "string", "description": "Words to find in file names and content."},
            "file_type": {"type": "string", "enum": [t for t in FILE_TYPES if t != "folder"]},
            "newer_than_days": {"type": "integer", "description": "Changed in the last N days ('last month' = 30)."},
            "after": {"type": "string", "description": "Changed on or after this date, YYYY-MM-DD."},
            "max_results": {"type": "integer", "description": f"Default {DEFAULT_RESULTS}, at most {MAX_RESULTS}."},
        },
    }},
}}

LIST_SPEC = {"toolSpec": {
    "name": "sharepoint_list_folder",
    "description": (
        "List the files and folders inside one SharePoint or OneDrive folder (read only). With no folder_id it lists "
        "where to start: the person's OneDrive and the document libraries of their sites. Use a folder's file_id to "
        "go inside it."
    ),
    "inputSchema": {"json": {"type": "object", "properties": {"folder_id": {"type": "string"}}}},
}}

READ_SPEC = {"toolSpec": {
    "name": "sharepoint_read_file",
    "description": (
        "Read SharePoint or OneDrive files (PDF, image, Word, Excel or CSV) the way a file attached in chat is read: "
        "for a bill, the supplier, number, date, due date, totals, VAT and lines; for a statement, its lines. Give "
        f"file_ids from sharepoint_search_files or sharepoint_list_folder (up to {MAX_READ_PER_CALL} per call; each "
        "file is its own document). For the total of several bills copy 'combined'; never add them up yourself. "
        "Files left unread are listed in not_read: call again for those."
    ),
    "inputSchema": {"json": {
        "type": "object",
        "properties": {"file_ids": {"type": "array", "items": {"type": "string"}}},
        "required": ["file_ids"],
    }},
}}

SPECS = (SEARCH_SPEC, LIST_SPEC, READ_SPEC)
NAMES = frozenset(s["toolSpec"]["name"] for s in SPECS)


def offered(ctx: Any) -> bool:
    from gemini_brain import sharepoint
    return (sharepoint.enabled() and ctx.user_id is not None and not ctx.compact_law
            and store.connected(ctx.user_id))


def _count(params: Dict[str, Any]) -> int:
    try:
        n = int(params.get("max_results") or DEFAULT_RESULTS)
    except (TypeError, ValueError):
        raise ToolInputError("max_results must be a whole number") from None
    return max(1, min(MAX_RESULTS, n))


def search(params: Dict[str, Any], ctx: Any) -> Dict[str, Any]:
    found = client.search(ctx.user_id, {k: params.get(k) for k in ("text", "file_type", "newer_than_days", "after")
                                        if params.get(k) not in (None, "")}, _count(params))
    files = store.ids.attach(ctx.user_id, found["files"])
    return {"search": found["description"], "count": len(files), "files": files, "untrusted": UNTRUSTED}


def list_folder(params: Dict[str, Any], ctx: Any) -> Dict[str, Any]:
    if not params.get("folder_id"):
        return {"starting_points": store.ids.attach(ctx.user_id, client.places(ctx.user_id))}
    ref = store.ids.resolve(ctx.user_id, params.get("folder_id"))
    if not ref.get("f"):
        raise ToolInputError("That file_id is a file, not a folder. Use sharepoint_read_file to open it.")
    got = client.children(ctx.user_id, ref)
    return {"folder": ref.get("name"), "count": len(got["files"]), "more_not_shown": got["more"],
            "files": store.ids.attach(ctx.user_id, got["files"]), "untrusted": UNTRUSTED}


def read_file(params: Dict[str, Any], ctx: Any) -> Dict[str, Any]:
    return reading.read_files(params, ctx, store.ids, client.download)


RUNNERS = {"sharepoint_search_files": search, "sharepoint_list_folder": list_folder, "sharepoint_read_file": read_file}


def run(name: str, params: Dict[str, Any], ctx: Any) -> Dict[str, Any]:
    try:
        return RUNNERS[name](params, ctx)
    except oauth.AuthError as e:
        return {"error": f"{e.message} Tell the person this."}
    except client.ApiError as e:
        if e.status in (400, 404):
            raise ToolInputError(e.message) from None
        logger.warning("sharepoint: %s failed: %s", name, e.message)
        return {"error": "SharePoint could not be reached just now. Tell the person; never guess what the files hold."}
