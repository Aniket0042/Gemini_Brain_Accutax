"""
tools.py — The tools the agent may call, and how each call runs.

Tenant scope comes from the request, never from the model: every tool runs on
the organizations selected in the chat, and the model can only narrow that set
(`organization_ids`), never widen it. A ToolInputError goes back to the model so
it can correct the call; any other failure becomes a short error the model must
pass on, never an empty answer.
"""
from __future__ import annotations

import concurrent.futures
import copy
import logging
import re
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, FrozenSet, List, Optional, Sequence, Tuple

from gemini_brain.accutax_api.client import AccutaxApiError, AccutaxCredential
from gemini_brain.config.settings import settings
from gemini_brain.semantic import cash_forecast, list_documents, query_metrics
from gemini_brain.semantic.catalog import ToolInputError, get_catalog
from gemini_brain.semantic.cube_client import CubeError
from gemini_brain.vat_return import form201, tool as vat_return
from gemini_brain.vat_review import tool as review_vat

logger = logging.getLogger("gemini_brain.agent.tools")

#: Longest one tool call may take, within the request deadline.
TOOL_TIMEOUT_SECONDS = 25.0
#: The VAT knowledge base loads its index on first use; allow for that.
VAT_KB_TIMEOUT_SECONDS = 15.0
FIGURES_UNAVAILABLE = "Figures are temporarily unavailable. Tell the user so; never estimate figures."

_pool = concurrent.futures.ThreadPoolExecutor(max_workers=4, thread_name_prefix="agent-tool")

#: Tools that read figures from Cube, on the organizations in scope.
DATA_TOOLS = {"query_metrics": query_metrics, "list_documents": list_documents, "cash_forecast": cash_forecast,
              "review_vat": review_vat, "vat_return": vat_return, "vat_201_draft": form201}

#: Write tool -> the module whose run(params, ctx) executes it.
WRITE_RUNNERS = {"draft_sales_document": "gemini_brain.invoicing.draft",
                 "copy_sales_document": "gemini_brain.invoicing.duplicate",
                 "create_customer": "gemini_brain.invoicing.customer",
                 "finalise_sales_invoice": "gemini_brain.invoicing.finalise",
                 "files_draft_bill": "gemini_brain.billing.bill"}

_SCOPE_PROPERTY = {
    "type": "array", "items": {"type": "integer"},
    "description": "Narrow to some of the organizations selected in this chat (their ids). Omit for all of them.",
}

VAT_KB_SPEC = {"toolSpec": {
    "name": "search_vat_kb",
    "description": (
        "UAE VAT and e-invoicing law from official Federal Tax Authority documents: rules, rates, penalties, "
        "deadlines, worked calculations. Returns numbered sources and the rules for citing them. "
        "Not for an organization's own figures."
    ),
    "inputSchema": {"json": {
        "type": "object",
        "properties": {"question": {"type": "string", "description": "The law question, self-contained"}},
        "required": ["question"],
    }},
}}

APP_GUIDE_SPEC = {"toolSpec": {
    "name": "app_guide",
    "description": (
        "How to do something in the Accutax app (menus, screens, steps), from the official user guide. "
        "Returns the matching guide sections, or no match."
    ),
    "inputSchema": {"json": {
        "type": "object",
        "properties": {"question": {"type": "string"}},
        "required": ["question"],
    }},
}}


READ_DOCUMENT_SPEC = {"toolSpec": {
    "name": "read_document",
    "description": (
        "More of a file the user attached in this chat than the question's block shows: the rest of a long text, "
        "all the lines of a bill or statement, or the fields and checks again. Only for files of this chat, by id."
    ),
    "inputSchema": {"json": {
        "type": "object",
        "properties": {
            "document_id": {"type": "string", "description": "The id of the attached file."},
            "part": {"type": "string", "enum": ["text", "items", "statement_lines", "fields"]},
            "offset": {"type": "integer", "description": "Where to start: a character for text, a row for lines."},
            "limit": {"type": "integer", "description": "How much to return; capped."},
        },
        "required": ["document_id", "part"],
    }},
}}


BAD_FILTER_VALUE = ("A filter value has the wrong form for its member, so nothing was read. Ids such as journal_id are whole "
                    "numbers taken from an earlier row (a number like JE-... goes in journal_number), and source_type is "
                    "one of INCOME, EXPENSE, MANUAL, BANK_TRANSACTION, ADJUSTMENT, PAYMENT. Correct the filter, or drop "
                    "it, and call again.")


@dataclass
class ToolContext:
    organization_ids: List[int]
    subject: str
    deadline: float  # time.monotonic() value for the whole request
    #: For read_document: whose chat this is and which attached files it holds. Empty = the tool is not offered.
    user_id: Optional[int] = None
    session_id: Optional[str] = None
    document_ids: Sequence[str] = ()
    authorize: Optional[Callable[[], None]] = None
    #: The FTA documents this request's VAT searches found, numbered once for the whole answer: url -> n, the source
    #: entries (as vat_kb.answer.sources_block makes them) and the numbers in their passages. `fta_block()` turns them
    #: into the sources block under the answer, so a [2] in the text is always the same document.
    fta_numbers: Dict[str, int] = field(default_factory=dict)
    fta_sources: List[Dict[str, Any]] = field(default_factory=list)
    fta_evidence: List[float] = field(default_factory=list)
    #: The tools this request's agent may call (agent/profiles.py); None means every tool.
    allowed_tools: Optional[FrozenSet[str]] = None
    #: Keys of review findings the person marked as not a problem (vat_review.tool.item_key); review_vat leaves them out.
    dismissed: FrozenSet[str] = frozenset()
    #: The person's Accutax bearer, for write actions only (accutax_api). Hidden from repr; never sent to the model.
    accutax: Optional[AccutaxCredential] = field(default=None, repr=False)
    #: Whether this person may use write actions now (actions.enabled_for), decided by the route.
    write_actions: bool = False
    #: Names of the selected organizations, for the cards (organization id -> name).
    org_names: Dict[int, str] = field(default_factory=dict)
    #: Cards built by write tools this request (invoicing/blocks.py); shown under the answer.
    cards: List[Dict[str, Any]] = field(default_factory=list)
    #: search_vat_kb for an outside AI host (the MCP connector): short rules and fewer passages
    #: (vat_kb.answer.compact_block) instead of the agent's full prompt block.
    compact_law: bool = False
    #: Offer make_chart (agent/chart_tool.py) to this request. Off for the MCP connector, bots and scheduled runs.
    chart_tool: bool = False

    def allows(self, name: str) -> bool:
        return self.allowed_tools is None or name in self.allowed_tools

    def scope(self, requested: Any) -> List[int]:
        """The selected organizations, narrowed to the ones the model named. Never widened."""
        if not requested:
            return list(self.organization_ids)
        try:
            wanted = {int(o) for o in requested}
        except (TypeError, ValueError):
            raise ToolInputError("organization_ids must be a list of organization ids") from None
        outside = sorted(wanted - set(self.organization_ids))
        if outside:
            raise ToolInputError(f"Organizations {outside} are not selected in this chat")
        return [o for o in self.organization_ids if o in wanted]

    def call_deadline(self, budget: float = TOOL_TIMEOUT_SECONDS) -> float:
        return min(self.deadline, time.monotonic() + budget)


def _with_scope(spec: Dict[str, Any]) -> Dict[str, Any]:
    spec = copy.deepcopy(spec)
    spec["toolSpec"]["inputSchema"]["json"]["properties"]["organization_ids"] = _SCOPE_PROPERTY
    return spec


def specs(ctx: ToolContext) -> List[Dict[str, Any]]:
    """Tool definitions for this request. Without Cube, only the law and guide tools are offered."""
    out: List[Dict[str, Any]] = []
    try:
        catalog = get_catalog(ctx.organization_ids, ctx.subject, ctx.call_deadline())
        out += [_with_scope(query_metrics.tool_spec(catalog)), _with_scope(list_documents.tool_spec(catalog))]
        if cash_forecast.available(list(catalog.views)):
            out.append(_with_scope(cash_forecast.tool_spec()))
        if "purchases" in catalog.views:
            out.append(_with_scope(review_vat.tool_spec()))
        if "vat" in catalog.views:
            out.append(_with_scope(vat_return.tool_spec()))
        if "sales" in catalog.views and "purchases" in catalog.views:
            out.append(_with_scope(form201.tool_spec()))
    except Exception as e:  # noqa: BLE001 - the agent still answers law and how-to questions
        logger.warning("agent: Cube catalog unavailable, figure tools left out: %s", e)
    out += [VAT_KB_SPEC, APP_GUIDE_SPEC, vat_return.PENALTY_SPEC]
    if settings.mail_inbox_tools_enabled:
        from gemini_brain.mail_inbox import tool as inbox_tool
        out += [_with_scope(s) for s in inbox_tool.SPECS]
    from gemini_brain.gmail import tool as gmail_tool
    if gmail_tool.offered(ctx):
        out += list(gmail_tool.SPECS)
        from gemini_brain.gmail import actions as gmail_actions
        if gmail_actions.offered(ctx):
            out += list(gmail_actions.SPECS)
    from gemini_brain.outlook import tool as outlook_tool
    if outlook_tool.offered(ctx):
        out += list(outlook_tool.SPECS)
        from gemini_brain.outlook import actions as outlook_actions
        if outlook_actions.offered(ctx):
            out += list(outlook_actions.SPECS)
    from gemini_brain.sharepoint import tool as sharepoint_tool
    if sharepoint_tool.offered(ctx):
        out += list(sharepoint_tool.SPECS)
    from gemini_brain.gdrive import tool as gdrive_tool
    if gdrive_tool.offered(ctx):
        out += list(gdrive_tool.SPECS)
    from gemini_brain.files import actions_tool as file_actions
    if file_actions.offered(ctx):
        out += file_actions.specs(ctx)
    from gemini_brain.files import save as file_save
    if file_save.offered(ctx):
        out.append(file_save.spec(ctx))
    if ctx.document_ids:
        out.append(READ_DOCUMENT_SPEC)
    if ctx.write_actions:
        from gemini_brain.invoicing import customer as sales_customer
        from gemini_brain.invoicing import draft as sales_draft
        from gemini_brain.invoicing import duplicate as sales_copy
        from gemini_brain.invoicing import finalise as sales_finalise
        out += [sales_draft.SPEC, sales_copy.SPEC, sales_customer.SPEC, sales_finalise.SPEC]
        if file_actions.offered(ctx):
            from gemini_brain.billing import bill as file_bill
            out.append(file_bill.SPEC)
    out = [s for s in out if ctx.allows(s["toolSpec"]["name"]) and _write_allowed(s["toolSpec"]["name"], ctx)]
    if ctx.chart_tool:  # a control tool: every agent may use it, whatever its tool list
        from gemini_brain.agent import chart_tool
        out.append(chart_tool.SPEC)
    return out


def writes_offered(ctx: ToolContext) -> bool:
    """Whether this request offers any write tool (the prompt then adds its rules for drafts)."""
    from gemini_brain import actions
    return any(ctx.allows(n) and _write_allowed(n, ctx) for n in actions.WRITE_TOOLS)


def _write_allowed(name: str, ctx: ToolContext) -> bool:
    """A write tool only when it is switched on and this request may write (the person's own Accutax bearer and
    the AI_WRITE_USERS list). Any other tool: always."""
    from gemini_brain import actions
    if name not in actions.WRITE_TOOLS:
        return True
    return ctx.write_actions and bool(ctx.accutax) and actions.tool_enabled(name)


def execute(name: str, params: Any, ctx: ToolContext) -> Tuple[Dict[str, Any], bool]:
    """Run one tool call. Returns (result, ok); never raises."""
    # Authority failures terminate work; they must not become a recoverable
    # model/tool error that the agent can ignore on its next call.
    if ctx.authorize:
        ctx.authorize()
    params = params if isinstance(params, dict) else {}
    if name == "make_chart":
        from gemini_brain.agent import chart_tool
        if not ctx.chart_tool:
            return {"error": "Charts are not offered in this chat."}, False
        return chart_tool.run(params), True
    if not ctx.allows(name):  # the model named a tool its agent was not offered
        return {"error": f"The tool {name!r} is not available to this agent."}, False
    if not _write_allowed(name, ctx):  # a write tool that was not offered to this request
        return {"error": f"The tool {name!r} is not available in this chat."}, False
    try:
        if name in DATA_TOOLS:
            orgs = ctx.scope(params.get("organization_ids"))
            tool = DATA_TOOLS[name]
            args = {k: v for k, v in params.items() if k != "organization_ids"}
            extra = {"exclude": ctx.dismissed} if name == "review_vat" and ctx.dismissed else {}
            return tool.run(args, organization_ids=orgs, subject=ctx.subject, deadline=ctx.call_deadline(), **extra), True
        if name == "search_vat_kb":
            return _search_vat_kb(params, ctx), True
        if name == "app_guide":
            return _app_guide(params), True
        if name == "vat_penalty":
            return vat_return.penalty_run(params), True
        if name == "read_document":
            return _read_document(params, ctx), True
        if name in ("list_inbox_documents", "read_inbox_document"):
            return _inbox(name, params, ctx), True
        if name in ("search_mail", "read_mail", "read_mail_attachment"):
            from gemini_brain.gmail import tool as gmail_tool
            if not gmail_tool.offered(ctx):
                return {"error": "Gmail is not connected in this chat. Tell the person to connect Gmail first."}, False
            res = gmail_tool.run(name, params, ctx)
            return res, "error" not in res
        if name in ("draft_email", "organize_mail", "export_mail_attachments"):
            from gemini_brain.gmail import actions as gmail_actions
            if not gmail_actions.offered(ctx):
                return {"error": "Gmail actions are not available in this chat. Tell the person."}, False
            res = gmail_actions.run(name, params, ctx)
            return res, "error" not in res
        if name in ("outlook_search_mail", "outlook_read_mail", "outlook_read_attachment"):
            from gemini_brain.outlook import tool as outlook_tool
            if not outlook_tool.offered(ctx):
                return {"error": "Outlook is not connected in this chat. Tell the person to connect Outlook first."}, False
            res = outlook_tool.run(name, params, ctx)
            return res, "error" not in res
        if name in ("outlook_draft_email", "outlook_organize_mail", "outlook_export_attachments"):
            from gemini_brain.outlook import actions as outlook_actions
            if not outlook_actions.offered(ctx):
                return {"error": "Outlook actions are not available in this chat. Tell the person."}, False
            res = outlook_actions.run(name, params, ctx)
            return res, "error" not in res
        if name in ("sharepoint_search_files", "sharepoint_list_folder", "sharepoint_read_file"):
            from gemini_brain.sharepoint import tool as sharepoint_tool
            if not sharepoint_tool.offered(ctx):
                return {"error": "SharePoint is not connected in this chat. Tell the person to connect SharePoint first."}, False
            res = sharepoint_tool.run(name, params, ctx)
            return res, "error" not in res
        if name in ("drive_search_files", "drive_read_file"):
            from gemini_brain.gdrive import tool as gdrive_tool
            if not gdrive_tool.offered(ctx):
                return {"error": "Google Drive is not connected in this chat. Tell the person to connect Google Drive first."}, False
            res = gdrive_tool.run(name, params, ctx)
            return res, "error" not in res
        if name in ("files_check_bills", "files_reconcile_statement"):
            from gemini_brain.files import actions_tool as file_actions
            if not file_actions.offered(ctx):
                return {"error": "No file store is connected in this chat. Tell the person to connect SharePoint or Google Drive first."}, False
            res = file_actions.run(name, params, ctx)
            return res, "error" not in res
        if name == "files_save_report":
            from gemini_brain.files import save as file_save
            if not file_save.offered(ctx):
                return {"error": "Saving to a file store is not available here. The person must connect SharePoint or "
                                 "Google Drive again and allow saving files."}, False
            res = file_save.run(name, params, ctx)
            return res, "error" not in res
        if name in WRITE_RUNNERS:
            import importlib
            return importlib.import_module(WRITE_RUNNERS[name]).run(params, ctx), True
        return {"error": f"Unknown tool {name!r}"}, False
    except ToolInputError as e:
        return {"error": str(e)}, False
    except AccutaxApiError as e:
        return {"error": f"{e.user_message} Tell the person this; nothing was prepared."}, False
    except CubeError as e:
        logger.warning("agent: %s failed in Cube: %s", name, e)
        if "invalid input" in str(e):  # the database refused a filter value the model wrote: it can correct that
            return {"error": BAD_FILTER_VALUE}, False
        return {"error": FIGURES_UNAVAILABLE}, False
    except Exception as e:  # noqa: BLE001
        logger.warning("agent: tool %s failed: %s", name, e, exc_info=True)
        return {"error": f"The {name} tool failed. Tell the user this part could not be answered."}, False


def _inbox(name: str, params: Dict[str, Any], ctx: ToolContext) -> Dict[str, Any]:
    """The organization's Accutax inbox (mail_inbox/tool.py), on the organizations in scope."""
    from gemini_brain.mail_inbox import tool as inbox_tool
    if not settings.mail_inbox_tools_enabled:
        raise ToolInputError(f"The tool {name!r} is not available in this chat.")
    orgs = ctx.scope(params.get("organization_ids"))
    args = {k: v for k, v in params.items() if k != "organization_ids"}
    run = inbox_tool.run_list if name == "list_inbox_documents" else inbox_tool.run_read
    return run(args, organization_ids=orgs)


def _read_document(params: Dict[str, Any], ctx: ToolContext) -> Dict[str, Any]:
    """More of an attached file. Only files of this chat and this user; anything else is a tool error."""
    from gemini_brain.uploads import context as upload_context
    from gemini_brain.uploads import store

    upload_id = str(params.get("document_id") or "").strip()
    if upload_id not in set(ctx.document_ids) or ctx.user_id is None:
        raise ToolInputError("document_id is not a file attached in this chat")
    rec = store.get_for_user(upload_id, ctx.user_id, session_id=ctx.session_id, action="read_document")
    payload = store.load_extract(upload_id) if rec is not None else None
    if rec is None or payload is None:
        raise ToolInputError("that file is no longer available")
    try:
        return upload_context.read_part(upload_context.AttachedDocument(rec, payload), str(params.get("part") or ""),
                                        params.get("offset") or 0, params.get("limit"))
    except (ValueError, TypeError) as e:
        raise ToolInputError(str(e)) from None


def _question(params: Dict[str, Any]) -> str:
    question = str(params.get("question") or "").strip()
    if not question:
        raise ToolInputError("question is required")
    return question


def _search_vat_kb(params: Dict[str, Any], ctx: ToolContext) -> Dict[str, Any]:
    question = _question(params)
    if not settings.vat_kb_enabled or not settings.vat_kb_dir:
        return {"available": False, "note": "The VAT knowledge base is not available. Say so; do not answer from memory."}

    def search():
        from gemini_brain.vat_kb.retrieval import load_knowledge_base
        kb = load_knowledge_base(settings.vat_kb_dir)
        return None if kb is None else kb.search(question)

    timeout = max(1.0, min(VAT_KB_TIMEOUT_SECONDS, ctx.deadline - time.monotonic()))
    result = _pool.submit(search).result(timeout=timeout)
    if result is None:
        return {"available": False, "note": "The VAT knowledge base is not available. Say so; do not answer from memory."}
    if not result.hits:
        return {"available": True, "confident": False,
                "note": "No FTA source matches this question. Say so; do not answer from memory."}
    from gemini_brain.vat_kb.answer import compact_block, prompt_block, sources_block
    if ctx.compact_law:
        prompt_block = compact_block  # noqa: F811 - same signature, shorter text for an outside host
    # One numbering for every search of this request: a document found twice keeps its number.
    for chunk in result.sources():
        ctx.fta_numbers.setdefault(chunk.url, len(ctx.fta_numbers) + 1)
    block = sources_block(question, result, ctx.fta_numbers)
    known = {s["n"] for s in ctx.fta_sources}
    ctx.fta_sources += [s for s in block["sources"] if s["n"] not in known]
    ctx.fta_evidence += block["evidence_numbers"]
    return {"available": True, "confident": bool(result.confident),
            "sources_and_rules": prompt_block(question, result, ctx.fta_numbers)}


def _app_guide(params: Dict[str, Any]) -> Dict[str, Any]:
    from gemini_brain.knowledge.guide_loader import guide_context_for, guide_coverage_for
    question = _question(params)
    coverage = guide_coverage_for(question) or {}
    status = coverage.get("status")
    out = {"status": status, "matched_section": coverage.get("matched_section"), "app_url": coverage.get("app_url")}
    if status in ("no_match", "guide_missing"):
        out["note"] = "The guide has no section for this. Say so; never invent menus or steps."
    else:
        out["guide"] = guide_context_for(question)
    return out


_CITE = re.compile(r"\[(\d{1,2}(?:\s*,\s*\d{1,2})*)\]")


def fta_block(ctx: ToolContext, answer: str) -> Optional[Dict[str, Any]]:
    """The sources block for an answer that cites FTA documents found by search_vat_kb: only the documents it cites,
    under their numbers. None when the answer cites none (or the request made no VAT search)."""
    if not ctx.fta_sources or not answer:
        return None
    cited = {int(n) for m in _CITE.finditer(answer) for n in re.split(r"\s*,\s*", m.group(1))}
    sources = sorted((s for s in ctx.fta_sources if s["n"] in cited), key=lambda s: s["n"])
    if not sources:
        return None
    rows = [f"{s['n']}. [{s['title']}]({s['url']})" + (f" (issued {s['issued']})" if s.get("issued") else "") for s in sources]
    return {"type": "fta_sources", "authority": "Federal Tax Authority", "jurisdiction": "UAE", "sources": sources,
            "evidence_numbers": sorted(set(ctx.fta_evidence)), "text": "**Sources — Federal Tax Authority**\n\n" + "\n".join(rows)}


def result_rows(results: Sequence[Dict[str, Any]]) -> int:
    return sum(int(r.get("row_count") or 0) for r in results)
