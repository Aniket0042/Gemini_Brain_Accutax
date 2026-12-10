"""
actions_tool.py — Agent actions on connected file stores (SharePoint / OneDrive and Google Drive), read only.

files_check_bills: read the bills in a folder and compare each with the bills in the books. The verdicts and the
totals are worked out in code (files/bills.py); the model only writes the summary around the table.
"""
from __future__ import annotations

import datetime as dt
import logging
import time
from typing import Any, Dict, List, Tuple

from gemini_brain.config.settings import settings
from gemini_brain.files import MAX_READ_PER_CALL, MAX_RESULTS, UNTRUSTED, bills, reading, statement
from gemini_brain.gmail import tool as gmail_tool
from gemini_brain.semantic import periods
from gemini_brain.semantic.catalog import ToolInputError
from gemini_brain.vat_review.scan import scan_bills

logger = logging.getLogger("gemini_brain.files.actions_tool")

#: Most files one check reads (each takes seconds); the rest are listed as not checked, for a second call.
MAX_FILES_PER_CHECK = 25

STORES = ("sharepoint", "gdrive")
STORE_WORDS = {"sharepoint": "SharePoint or OneDrive", "gdrive": "Google Drive"}

CHECK_BILLS = "files_check_bills"
RECONCILE = "files_reconcile_statement"
SHEET_TYPES = (".xlsx", ".xlsm", ".csv")
#: Rows of each list shown to the model; the counts and totals always cover every row.
LIST_CAP = 60


def _module(store: str):
    """(tool module, client, store) of one connector."""
    if store == "sharepoint":
        from gemini_brain.sharepoint import client, store as st, tool
    else:
        from gemini_brain.gdrive import client, store as st, tool
    return tool, client, st


def _stores_for(ctx: Any) -> List[str]:
    return [s for s in STORES if _module(s)[0].offered(ctx)]


def specs(ctx: Any) -> List[Dict[str, Any]]:
    stores = _stores_for(ctx)
    if not stores:
        return []
    where = " or ".join(STORE_WORDS[s] for s in stores)
    return [_check_spec(stores, where), _reconcile_spec(stores)]


def _reconcile_spec(stores: List[str]) -> Dict[str, Any]:
    return {"toolSpec": {
        "name": RECONCILE,
        "description": (
            "Reconcile a supplier's statement stored in the person's connected file store with the supplier's bills "
            "in the books (read only). Reads the statement (PDF, Excel or CSV) and gives, worked out in code: the "
            "statement invoices matched with booked bills (with any difference), the invoices only on the statement "
            "(not in the books), the booked bills the statement does not list, the payments and credits on it, and "
            "the totals. Give the statement's file_id. Excel and CSV statements need supplier (the supplier's name); "
            "a PDF names its own supplier. Copy the tables and totals; never match or add up lines yourself."),
        "inputSchema": {"json": {
            "type": "object",
            "properties": {
                "store": {"type": "string", "enum": stores, "description": "Which connected store the file is in."},
                "file_id": {"type": "string", "description": "The statement's file_id."},
                "supplier": {"type": "string", "description": "The supplier's name as in the books. Needed for Excel and CSV."},
                "organization_id": {"type": "integer", "description": "The organization whose books to compare with."},
            },
            "required": ["store", "file_id"],
        }},
    }}


def _check_spec(stores: List[str], where: str) -> Dict[str, Any]:
    return {"toolSpec": {
        "name": CHECK_BILLS,
        "description": (
            f"Check the bills in a folder of the person's connected {where} against the bills in the books (read only). "
            "Reads each bill and gives one row per file with a verdict worked out in code: booked, different (net, VAT "
            "or date differs), not_booked, duplicate_in_folder, duplicate_in_books, not_a_bill or not_read, plus any "
            "missing details (supplier tax number, bill number, VAT amount) and the amount not in the books. Give the "
            "folder's file_id (from a search or folder listing) as folder_id, or file_ids for chosen files. Copy the "
            "verdicts and the totals; never judge a bill yourself. Files left over are listed in not_checked: call "
            "again with their file_ids. Use organization_id when more than one organization is selected."),
        "inputSchema": {"json": {
            "type": "object",
            "properties": {
                "store": {"type": "string", "enum": stores, "description": "Which connected store the files are in."},
                "folder_id": {"type": "string", "description": "A folder's file_id: its files are checked."},
                "file_ids": {"type": "array", "items": {"type": "string"},
                             "description": "Files to check, instead of a folder."},
                "organization_id": {"type": "integer", "description": "The organization whose books to compare with."},
            },
            "required": ["store"],
        }},
    }}


def _organization(params: Dict[str, Any], ctx: Any) -> int:
    wanted = params.get("organization_id")
    chosen = ctx.scope([wanted] if wanted else None)
    if len(chosen) != 1:
        raise ToolInputError("More than one organization is selected: ask which one, then give organization_id.")
    return chosen[0]


def _folder_files(store: str, folder_id: str, ctx: Any) -> Tuple[List[Dict[str, Any]], str, bool]:
    """The files directly inside a folder (short ids attached), the folder's name, and whether more exist."""
    _, client, st = _module(store)
    ref = st.ids.resolve(ctx.user_id, folder_id)
    if not ref.get("f"):
        raise ToolInputError("That folder_id is a file, not a folder. Pass it as file_ids to check one file.")
    if store == "sharepoint":
        got = client.children(ctx.user_id, ref)
        raw, more = got["files"], got["more"]
    else:
        got = client.search(ctx.user_id, {"folder_id": ref["id"], "folder_name": ref.get("name")}, MAX_RESULTS + 1)
        raw, more = got["files"], len(got["files"]) > MAX_RESULTS
    files = st.ids.attach(ctx.user_id, raw)
    return [f for f in files if f.get("kind") != "folder"], ref.get("name") or "the folder", more


def _read_all(store: str, ids: List[str], ctx: Any) -> Tuple[List[Dict[str, Any]], List[str]]:
    """Read the files in batches; returns the entries and the short ids not reached (limit, time)."""
    _, client, st = _module(store)
    entries: List[Dict[str, Any]] = []
    todo = ids[:MAX_FILES_PER_CHECK]
    left = ids[MAX_FILES_PER_CHECK:]
    for i in range(0, len(todo), MAX_READ_PER_CALL):
        batch = todo[i:i + MAX_READ_PER_CALL]
        deadline = getattr(ctx, "deadline", None)
        if entries and deadline is not None and deadline - time.monotonic() < gmail_tool.RESERVE_SECONDS:
            left = todo[i:] + left
            break
        out = reading.read_files({"file_ids": batch}, ctx, st.ids, client.download)
        got = out.get("files")
        entries.extend(got if got is not None else [out])
        left = [n["file_id"] for n in out.get("not_read") or [] if n.get("file_id")] + left
    return entries, left


def check_bills(params: Dict[str, Any], ctx: Any) -> Dict[str, Any]:
    store = params.get("store")
    if store not in _stores_for(ctx):
        raise ToolInputError(f"store must be one of {_stores_for(ctx)}")
    org = _organization(params, ctx)
    folder = None
    folder_more = False
    if params.get("folder_id"):
        listed, folder, folder_more = _folder_files(store, params["folder_id"], ctx)
        ids = [f["file_id"] for f in listed]
        if not ids:
            return {"folder": folder, "files": 0, "note": "The folder holds no files (subfolders are not opened)."}
    else:
        ids = reading.wanted_ids(params)
    entries, not_checked = _read_all(store, ids, ctx)

    today = periods.today_in(settings.report_timezone)
    start, end = bills.books_range(entries, today)
    deadline = ctx.call_deadline()
    scan = scan_bills(org, start, end, subject=ctx.subject, deadline=deadline)
    # By file name, so the later of two copies is the one called the duplicate, whatever order the store listed.
    entries = sorted(entries, key=lambda e: str(e.get("filename") or "").lower())
    rows = bills.judge(entries, scan.bills)
    out: Dict[str, Any] = {
        "folder": folder, "organization_id": org, "books_from": start.isoformat(), "books_to": end.isoformat(),
        "summary": bills.summarize(rows), "rows": rows,
        "note": ("Verdicts and totals are worked out in code: copy them. Report every row; name the files with a "
                 "missing detail. A duplicate_in_folder or duplicate_in_books row is one bill counted more than once."),
        "untrusted": UNTRUSTED,
    }
    if not scan.complete:
        out["books_incomplete"] = (f"The books could not be listed in full ({scan.why_incomplete}). A not_booked verdict "
                                   "may be wrong: say so, and do not call the total not in the books final.")
    if not_checked:
        out["not_checked"] = not_checked
        out["not_checked_note"] = "These files were not read this time. Call again with these file_ids."
    if folder_more:
        out["folder_has_more"] = "The folder holds more files than were listed; ask for a narrower search."
    return out


def _capped(rows: List[Any]) -> Dict[str, Any]:
    return {"rows": rows[:LIST_CAP], "count": len(rows), **({"shown": LIST_CAP} if len(rows) > LIST_CAP else {})}


def reconcile_statement(params: Dict[str, Any], ctx: Any) -> Dict[str, Any]:
    from gemini_brain.uploads import store as upload_store

    store = params.get("store")
    if store not in _stores_for(ctx):
        raise ToolInputError(f"store must be one of {_stores_for(ctx)}")
    short = str(params.get("file_id") or "").strip()
    if not short:
        raise ToolInputError("Give the statement's file_id from a search or folder listing.")
    org = _organization(params, ctx)
    _, client, st = _module(store)
    ref = st.ids.resolve(ctx.user_id, short)
    try:
        content, name = client.download(ctx.user_id, ref)
    except reading.NotReadable as e:
        return {"error": e.note}
    supplier = str(params.get("supplier") or "").strip()
    closing = None
    if name.lower().endswith(SHEET_TYPES):
        parsed = statement.sheet_lines(content, name)
        if parsed.get("note"):
            return {"error": parsed["note"]}
        lines, closing = parsed["lines"], parsed.get("closing_balance")
    else:
        try:
            read = gmail_tool.read_file_bytes(content, {"number": 1, "filename": name}, ctx, statement.MAX_LINES)
        except upload_store.DailyLimitReached:
            raise ToolInputError("The daily page limit for reading files is reached. Tell the person; try tomorrow.") from None
        if not read.get("read"):
            return {"error": read.get("note") or "The statement could not be read. Tell the person."}
        fields = read.get("fields") or {}
        if fields.get("document_type") != "statement" and not read.get("statement_lines"):
            return {"error": "This file is not a statement (it reads as a different document). Tell the person."}
        lines = statement.clean_lines(read.get("statement_lines") or [])
        closing = fields.get("closing_balance")
        supplier = supplier or str(fields.get("vendor_name") or "").strip()
    if not lines:
        return {"error": "No statement lines could be read from this file. Tell the person; never guess them."}
    if not supplier:
        raise ToolInputError("The statement does not name its supplier: ask the person who the supplier is and give supplier.")
    today = periods.today_in(settings.report_timezone)
    start, end = statement.period(lines, today)
    scan = scan_bills(org, start, end, subject=ctx.subject, deadline=ctx.call_deadline())
    result = statement.reconcile(lines, scan.bills, supplier)
    out: Dict[str, Any] = {
        "file": name, "supplier": supplier, "organization_id": org, "statement_lines": len(lines),
        "statement_closing_balance": closing, "books_from": start.isoformat(), "books_to": end.isoformat(),
        "totals": result["totals"], "bills_of_this_supplier_in_books": result["books_bills_for_supplier"],
        "matched": _capped(result["matched"]), "only_on_statement": _capped(result["only_on_statement"]),
        "only_in_books": _capped(result["only_in_books"]), "credits": _capped(result["credits"]),
        "note": ("Matching and totals are worked out in code: copy them. invoice_gap is the invoices only on the "
                 "statement less the bills only in the books; it is not the supplier's balance, because payments are "
                 "not matched. Report every difference."),
        "untrusted": UNTRUSTED,
    }
    if result["books_bills_for_supplier"] == 0:
        out["warning"] = ("No bills of this supplier were found in the books for these dates: check the supplier's "
                          "name as it is in the books before telling the person every invoice is missing.")
    if not scan.complete:
        out["books_incomplete"] = (f"The books could not be listed in full ({scan.why_incomplete}). A missing invoice "
                                   "may be wrong: say so.")
    return out


RUNNERS = {CHECK_BILLS: check_bills, RECONCILE: reconcile_statement}
NAMES = frozenset(RUNNERS)


def offered(ctx: Any) -> bool:
    return bool(_stores_for(ctx)) and bool(ctx.organization_ids)


def run(name: str, params: Dict[str, Any], ctx: Any) -> Dict[str, Any]:
    from gemini_brain.gdrive import client as gdrive_client, oauth as gdrive_oauth
    from gemini_brain.sharepoint import client as sp_client, oauth as sp_oauth

    try:
        return RUNNERS[name](params, ctx)
    except (gdrive_oauth.AuthError, sp_oauth.AuthError) as e:
        return {"error": f"{e.message} Tell the person this."}
    except (gdrive_client.ApiError, sp_client.ApiError) as e:
        if e.status in (400, 404):
            raise ToolInputError(e.message) from None
        logger.warning("files: %s failed: %s", name, e.message)
        return {"error": "The file store could not be reached just now. Tell the person; never guess what the files hold."}
