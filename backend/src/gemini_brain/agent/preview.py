"""
preview.py — Answer a chat with the agent, as "Accutax AI".

Every chat is answered here (the module keeps its name from when the agent was a
preview beside the old answer path). The turn is saved to the thread, so the
thread shows it and follow-ups have context.
"""
from __future__ import annotations

import contextlib
import logging
import re
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Sequence

from gemini_brain.agent import answer_log, links, tiles
from gemini_brain.config.settings import settings
from gemini_brain.policy.figure_sources import badge_agrees, figure_sources

logger = logging.getLogger("gemini_brain.agent.preview")

PRIMARY_LABEL = "Accutax AI"

_STEP = {
    "query_metrics": "Pulling your figures",
    "list_documents": "Looking through your documents",
    "cash_forecast": "Projecting your cash flow",
    "search_vat_kb": "Looking up UAE VAT law",
    "app_guide": "Checking the Accutax guide",
    "review_vat": "Reviewing your bills for VAT issues",
    "vat_return": "Working out your VAT return",
    "vat_201_draft": "Drafting your VAT 201 return",
    "vat_penalty": "Calculating the penalty",
    "read_document": "Reading your file",
    "list_inbox_documents": "Checking your Accutax inbox",
    "read_inbox_document": "Reading an inbox document",
    "search_mail": "Searching your Gmail",
    "read_mail": "Reading an email",
    "read_mail_attachment": "Opening an email attachment",
    "draft_email": "Writing a Gmail draft",
    "organize_mail": "Preparing a Gmail change",
    "export_mail_attachments": "Packing attachments into a ZIP",
    "outlook_search_mail": "Searching your Outlook",
    "outlook_read_mail": "Reading an Outlook email",
    "outlook_read_attachment": "Opening an Outlook attachment",
    "outlook_draft_email": "Writing an Outlook draft",
    "outlook_organize_mail": "Preparing an Outlook change",
    "outlook_export_attachments": "Packing Outlook attachments into a ZIP",
    "sharepoint_search_files": "Searching your SharePoint",
    "sharepoint_list_folder": "Listing a SharePoint folder",
    "sharepoint_read_file": "Reading a SharePoint file",
    "drive_search_files": "Searching your Google Drive",
    "drive_read_file": "Reading a Google Drive file",
    "files_check_bills": "Checking the bills in a folder against your books",
    "files_save_report": "Preparing to save a report to your files",
    "files_reconcile_statement": "Matching a supplier statement with your books",
    "files_draft_bill": "Preparing a draft bill from a file",
}

#: query_metrics views, as a person would name them ("Pulling your profit and loss").
_VIEW_WORDS = {
    "pnl": "profit and loss", "balance_sheet": "balance sheet", "sales": "sales figures",
    "purchases": "purchase figures", "receivables": "receivables", "payables": "payables",
    "vat": "VAT figures", "vat_settings": "VAT settings", "ledger": "ledger entries",
    "bank_accounts": "bank balances", "bank_transactions": "bank transactions", "inventory": "inventory",
    "payments": "payments", "payment_settlements": "payment history",
    "organization_directory": "organization details",
}

#: list_documents types ("Looking through your unpaid bills").
_DOC_WORDS = {
    "sales_invoices": "sales invoices", "bills": "bills", "open_receivables": "unpaid customer invoices",
    "open_payables": "unpaid bills", "payments": "payments", "payment_settlements": "payment records",
}


#: Period presets, as a person would say them ("for last quarter").
_PERIOD_WORDS = {
    "today": "today", "this_month": "this month", "last_month": "last month", "this_quarter": "this quarter",
    "last_quarter": "last quarter", "ytd": "the year to date", "last_year": "last year",
    "last_12_months": "the last 12 months", "last_7_days": "the last 7 days", "last_30_days": "the last 30 days",
    "last_60_days": "the last 60 days", "last_90_days": "the last 90 days",
}
_GRANULARITY_WORDS = {"day": "day by day", "week": "week by week", "month": "month by month",
                      "quarter": "quarter by quarter", "year": "year by year"}


def _day(value: Any) -> str:
    """'2025-03-31' as '31 Mar 2025'; anything else as given."""
    import datetime as dt
    try:
        d = dt.date.fromisoformat(str(value).strip()[:10])
    except ValueError:
        return str(value)
    return f"{d.day} {d.strftime('%b %Y')}"


def _period_words(params: Dict[str, Any]) -> str:
    """'for last quarter', 'from 1 Jan 2025 to 31 Mar 2025', 'as of 31 Dec 2025', or '' when no period was given."""
    period = params.get("period")
    if isinstance(period, dict):
        preset = period.get("preset")
        if preset in _PERIOD_WORDS:
            return "for " + _PERIOD_WORDS[preset]
        if period.get("start") and period.get("end"):
            return f"from {_day(period['start'])} to {_day(period['end'])}"
    if params.get("as_of"):
        return "as of " + _day(params["as_of"])
    return ""


def _group_words(params: Dict[str, Any]) -> str:
    """'by customer', 'by customer and age' from group_by members like 'receivables.customer_name'."""
    group = params.get("group_by")
    if not isinstance(group, (list, tuple)):
        return ""
    names = []
    for member in group[:2]:
        name = str(member).split(".")[-1]
        name = name[:-5] if name.endswith("_name") else name
        name = {"aging_bucket": "age", "document_date": "date"}.get(name, name)
        if name:
            names.append(name.replace("_", " "))
    return ("by " + " and ".join(names)) if names else ""


def step_label(name: str, params: Any) -> str:
    """A short, plain-English status line for one tool call, shown while the answer is being worked out.
    Built from the tool's own parameters by fixed rules: no model writes it."""
    label = _STEP.get(name, "Working on it")
    if isinstance(params, dict):
        view, kind = params.get("view"), params.get("type")
        extras = [_group_words(params)] if name in ("query_metrics", "list_documents") else []
        if name == "query_metrics":
            if view:
                label = "Pulling your " + _VIEW_WORDS.get(str(view), str(view).replace("_", " ") + " figures")
            if params.get("granularity") in _GRANULARITY_WORDS:
                extras.append(_GRANULARITY_WORDS[params["granularity"]])
            extras.append(_period_words(params))
        elif name == "list_documents":
            if kind:
                label = "Looking through your " + _DOC_WORDS.get(str(kind), str(kind).replace("_", " "))
            extras.append(_period_words(params))
        elif name == "cash_forecast" and isinstance(params.get("weeks"), int) and params["weeks"] > 0:
            extras.append(f"for the next {params['weeks']} weeks")
        elif view or kind:
            label += f": {str(view or kind).replace('_', ' ')}"
        label = " ".join([label] + [e for e in extras if e])
    return label + "…"


def answer(question: str, organization_ids: Sequence[int], org_meta: Callable[[], Dict[int, Dict[str, Any]]], *,
           session_id: Optional[str], user_id: int, db_name: str = "",
           progress: Optional[Callable[[str], None]] = None, brief: bool = False,
           model_key: Optional[str] = None, allowed_models: Optional[Sequence[str]] = None,
           documents: Optional[Sequence[Any]] = None, agent_key: Optional[str] = None,
           on_step: Optional[Callable[[Dict[str, Any]], None]] = None,
           dismissed: Sequence[str] = (),
           authorize: Optional[Callable[[], None]] = None,
           accutax_token: str = "", user_email: str = "", channel: str = "app",
           incognito: bool = False) -> Dict[str, Any]:
    """Answer with the agent and save the turn. Returns a QueryResponse-shaped dict. Never raises.
    `dismissed`: keys of review findings the person marked as not a problem in this browser; the review leaves them out.
    `on_step`: gets a step event as each tool call starts and finishes ({"phase", "tool", ...}), for the live run card.
    `agent_key`: the specialist agent the user picked (agent/profiles.py), already checked; None: the thread's last.
    `model_key`: the model the user picked ("auto" or None: the thread's last pick, else the default);
    `allowed_models`: the keys this user may pick (agent/models.allowed), checked here.
    `documents`: the files attached to this question (uploads.context.resolve), already checked.
    `accutax_token`: the person's own Accutax bearer, only for write actions (draft invoices and quotes they then
    confirm); never shown to the model or logged. `user_email`: for the AI_WRITE_USERS allow-list.
    `channel`: "mcp" for the MCP connector: its own per-minute limit (USAGE_RATE_PER_MINUTE_MCP), and no chart or
    file, which the host cannot show."""
    from gemini_brain.usage import ledger, limits
    decision = limits.check(user_id, organization_ids)
    if decision.action == limits.BLOCK:
        return limits.refused_response(decision)
    speed = decision.enforce == "hard" and not decision.internal
    # Speed limits: in the usage tables when they are on (shared by every copy of the service), else in this process.
    in_process = speed and not ledger.db_on()
    if in_process:
        busy = limits.gate.enter(int(user_id))
        if busy is not None:
            return limits.refused_response(busy)
    try:
        if decision.action == limits.LITE:  # the owner's bucket is used up: a cheaper model answers
            model_key = settings.usage_lite_model
            allowed_models = list(dict.fromkeys(list(allowed_models or []) + [model_key]))
        from gemini_brain.usage.store import Refused
        with contextlib.ExitStack() as stack:
            try:  # a refusal comes from entering the scope, before anything runs
                spend = stack.enter_context(ledger.scope(
                    "agent_answer", user_id=user_id, organization_ids=organization_ids, session_id=session_id,
                    model_mode=decision.model_mode,
                    gate=limits.speed_gate(channel) if speed and not in_process else None))
            except Refused as r:
                return limits.refused_response(limits.speed_refusal(r.code))
            response = _answer(question, organization_ids, org_meta, session_id=session_id, user_id=user_id,
                               db_name=db_name, progress=progress, brief=brief, model_key=model_key,
                               allowed_models=allowed_models, documents=documents,
                               lite=decision.action == limits.LITE, agent_key=agent_key, on_step=on_step,
                               dismissed=dismissed, authorize=authorize,
                               accutax_token=accutax_token, user_email=user_email, channel=channel,
                               incognito=incognito)
            spend.status = str(response.get("status") or "ok")
            # Every model call of this answer (also the ones outside the agent's own models), so the count on screen is
            # the one the usage records keep and a reopened chat shows the same total.
            counted = ledger.tokens_so_far(spend)
            if counted:
                response["token_usage"] = {**(response.get("token_usage") or {}), **counted}
        response["usage"] = limits.public(decision)
        return response
    finally:
        if in_process:
            limits.gate.leave(int(user_id))


def _answer(question: str, organization_ids: Sequence[int], org_meta: Callable[[], Dict[int, Dict[str, Any]]], *,
            session_id: Optional[str], user_id: int, db_name: str = "",
            progress: Optional[Callable[[str], None]] = None, brief: bool = False,
            model_key: Optional[str] = None, allowed_models: Optional[Sequence[str]] = None,
            documents: Optional[Sequence[Any]] = None, lite: bool = False,
            agent_key: Optional[str] = None, on_step: Optional[Callable[[Dict[str, Any]], None]] = None,
            dismissed: Sequence[str] = (),
            authorize: Optional[Callable[[], None]] = None,
            accutax_token: str = "", user_email: str = "", channel: str = "app",
            incognito: bool = False) -> Dict[str, Any]:
    """answer()'s work. `lite` (the owner's AI for the month is used up): UAE VAT law answers use the picked (lite)
    model too, and the thread keeps the model it had, so it is not stuck on the lite model once the bucket renews."""
    from gemini_brain.agent import models as agent_models
    from gemini_brain.agent import profiles
    from gemini_brain.agent.loop import run_agent
    from gemini_brain.privacy import sensitive

    started = time.monotonic()
    # A card number never goes further than this line: not to the model, the saved chat or any log.
    question, dropped = sensitive.drop(question)
    orgs = [int(o) for o in organization_ids]
    if authorize:
        authorize()
    session_id = usable_session_id(session_id)
    thread = thread_context(session_id, orgs, user_id, db_name)
    allowed_keys = list(allowed_models or [agent_models.DEFAULT_KEY])
    model = agent_models.resolve(model_key, allowed_keys, thread.model_key)
    profile = profiles.resolve(agent_key, thread.agent_key)
    # The default model keeps the agent's own settings (AGENT_MODEL_ID, AGENT_ANSWER_MODEL_ID).
    planner = model.planner()
    if planner is not None:
        # Write-only model (Gemma 4): the planner runs the tools and writes the fallback; this model writes the answer.
        model_ids = {"model_id": planner.bedrock_id(), "answer_model_id": planner.bedrock_id(),
                     "final_writer_id": model.bedrock_id()}
    else:
        model_ids = {} if model.key == agent_models.DEFAULT_KEY else {
            "model_id": model.bedrock_id(), "answer_model_id": model.bedrock_id()}
    if lite:
        model_ids["law_model_id"] = (planner or model).bedrock_id()
    try:
        meta = org_meta() or {}
    except Exception as e:  # noqa: BLE001 - names only label the answer
        logger.warning("agent preview: organization names unavailable: %s", e)
        meta = {}

    docs = list(documents or [])
    doc_prompt, doc_ids, doc_evidence = _document_context(docs, thread, meta, orgs)
    step = _stepper(on_step)

    def on_tool(name: str, params: Any) -> None:
        if progress:
            progress(step_label(name, params))
        step({"phase": "start", "tool": name, "label": step_label(name, params).rstrip("…")})
    # Through the MCP connector only text and tables reach the host: no chart or file is made or promised.
    delivery = None if channel == "mcp" else delivery_for(question, thread)
    attached = None if channel == "mcp" else attachment(question, delivery)
    rid, traces = _start_traces()
    try:
        result = run_agent(question, orgs, meta, history=thread.messages, turn_specs=thread.specs,
                           earlier_figures=thread.figures, subject=f"agent-preview:{user_id}", progress=on_tool,
                           tool_done=lambda name, ok, ms, rows: step(
                               {"phase": "done", "tool": name, "ok": ok, "ms": ms, "rows": rows}),
                           brief=brief, attachment=attached, documents=doc_prompt, document_ids=doc_ids,
                           document_evidence=doc_evidence, user_id=user_id, session_id=session_id, profile=profile,
                           dismissed=dismissed, chart_tool=channel != "mcp" and settings.chart_tool_enabled,
                           **_write_access(accutax_token, user_id, user_email),
                           **({"authorize":authorize} if authorize else {}), **model_ids,
                           # The MCP host asks fuller questions and waits longer than the app's chat.
                           **({"deadline_seconds": settings.agent_deadline_seconds_mcp} if channel == "mcp" else {}))
    finally:
        traces = _collect_traces(rid)
    delivery = with_chart_request(delivery, getattr(result, "chart_request", None))
    data = getattr(result, "data", None) or []
    if authorize:
        authorize()
    answer_text = result.answer or "I could not produce an answer for that request. Please try again."
    answer_text += writer_note(model, getattr(result, "final_writer", None))
    answer_text = links.link_documents(answer_text, links.document_links(data))
    cards = _document_cards(docs)
    review_cards = _review_cards(data)
    form201_cards = _form201_cards(data)
    _audit(data, docs, user_id=user_id, session_id=session_id, orgs=orgs)
    if review_cards or form201_cards:
        answer_text = _without_tables(answer_text, data)
    answer_text = sensitive.with_answer_line(answer_text, dropped)
    warning = sensitive.notice_block(dropped)
    blocks = ([warning] if warning else []) + agent_badge(profile) + (
        cards + tiles.kpi_tiles(data) + review_cards + form201_cards + _cash_cards(data) + list(getattr(result, "blocks", None) or [])
        + links.guide_buttons(data))
    if settings.figure_sources_enabled:
        # Figures the books do not hold are expected in a VAT-law answer and in one about an uploaded file: no
        # "not checked" marks there.
        books_only = not docs and not any(isinstance(b, dict) and b.get("type") == "fta_sources" for b in blocks)
        # The headline tiles under the answer carry figures of their own: trace those too.
        tiles_text = "\n".join(
            str(item.get("value")) for b in blocks if isinstance(b, dict) and b.get("type") == "kpi_grid"
            for item in b.get("items") or [] if isinstance(item, dict) and item.get("numeric"))
        traced = figure_sources(answer_text + ("\n\n" + tiles_text if tiles_text else ""), data,
                                earlier=thread.evidence, question=question,
                                known=thread.figures, flag_unchecked=books_only)
        if traced:
            blocks.append(traced)
    else:
        traced = None
    wants_files = delivery is not None and getattr(delivery, "mode", "none") != "none"
    if wants_files:
        step({"phase": "start", "tool": FILES_STEP, "label": "Putting your files together"})
    files_started = time.monotonic()
    files = [] if channel == "mcp" else _files(
        question, result, orgs, meta, user_id=user_id, session_id=session_id, answer_text=answer_text,
        delivery=delivery, documents=docs, title=profile.title_for(question))
    if wants_files:
        step({"phase": "done", "tool": FILES_STEP, "ok": any(b.get("type") == "artifact" for b in files) or not delivery.wants_file,
              "ms": int((time.monotonic() - files_started) * 1000), "rows": None})
    blocks += files
    privacy = privacy_block(result)
    if privacy:
        blocks.append(privacy)
    if session_id:
        if _save_turn(session_id, user_id, orgs, question, answer_text, db_name, blocks,
                      user_blocks=[_chips(docs)] if docs else None, incognito=incognito):
            record_turn(session_id, question, result.tool_calls, delivery, data, db_name,
                        model_key=None if lite else model.key, documents=docs, agent_key=profile.key)
            _mark_attached(docs)

    usage = dict(result.usage or {})
    usage["elapsed_seconds"] = round(time.monotonic() - started, 2)
    status, notice = _status_and_notice(result)
    response = {
        "answer": answer_text,
        "status": status,
        "notice": notice,
        "organizations": _org_chips(orgs, meta, figures_failed=bool(notice and notice["code"] == UNAVAILABLE)),
        "context_window": _context_window(session_id, usage, db_name),
        "token_usage": usage,
        "routing_info": {
            "type": 6 if result.route == "law" else 1,
            "type_label": "UAE VAT law (knowledge base)" if result.route == "law" else "Figures (governed metrics)",
            "path": f"agent_{result.route}",
            "reason": f"{PRIMARY_LABEL}: {len(result.tool_calls)} tool call(s)",
            "bedrock_model": None if result.route == "law" else _answer_model_id(model, result),
        },
        "policy": _policy(model, result.route, picker=len(allowed_keys) > 1, profile=profile,
                          writer=getattr(result, "final_writer", None)),
        "agent": {"key": profile.key, "name": profile.name},
        "agent_status": _agent_status(profile, result, data, blocks),
        "verification": badge_agrees(result.verification, traced) or None,
        "blocks": blocks or None,
        "api_traces": traces.get("api", []),
        "llm_traces": traces.get("llm", []),
        "agent_trace": [{"step": "tool", **{k: v for k, v in call.items() if k in ("name", "input", "ok", "ms", "rows", "error")}}
                        for call in result.tool_calls],
    }
    answer_log.record(question, orgs, user_id=user_id, session_id=session_id, brief=brief, attachment=attached,
                      result=result, response=response, documents=_log_documents(docs))
    return response


UNAVAILABLE = "UPSTREAM_UNAVAILABLE"
#: conversation_state key: the model that answered the thread's last turn, used when the next request says "auto".
MODEL_STATE_KEY = "model_key"
#: conversation_state key: the agent that answered the thread's last turn, used when the next request names none.
AGENT_STATE_KEY = "agent_key"


#: The step event name for building the chart and files after the answer is written.
FILES_STEP = "files"


def _write_access(accutax_token: str, user_id: Any, user_email: str) -> Dict[str, Any]:
    """run_agent's write-action arguments: the person's Accutax bearer, and whether they may use write actions."""
    from gemini_brain import actions
    from gemini_brain.accutax_api.client import AccutaxCredential
    credential = AccutaxCredential.of(accutax_token)
    return {"accutax_credential": credential,
            "write_actions": bool(credential) and actions.enabled_for(user_id, user_email)}


def _stepper(on_step: Optional[Callable[[Dict[str, Any]], None]]) -> Callable[[Dict[str, Any]], None]:
    """on_step, made safe: a failing callback never breaks the answer."""
    def step(event: Dict[str, Any]) -> None:
        if on_step is None:
            return
        try:
            on_step(event)
        except Exception as e:  # noqa: BLE001
            logger.debug("agent preview: step callback failed: %s", e)
    return step


def _agent_status(profile: Any, result: Any, data: Sequence[Dict[str, Any]],
                  blocks: Sequence[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """The one-line status a specialist's card shows after this run. Never raises."""
    if getattr(result, "status", "") != "ok":
        return None
    try:
        from gemini_brain.agent.status import status_for
        return status_for(profile, data, blocks)
    except Exception as e:  # noqa: BLE001 - the card shows no status instead
        logger.warning("agent preview: agent status not built: %s", e)
        return None


def agent_badge(profile: Any) -> List[Dict[str, Any]]:
    """The line above a specialist's answer that names it; [] for the general agent. Saved with the turn, so a
    reopened thread still shows which agent answered."""
    from gemini_brain.agent import profiles
    if profile is None or profile.key == profiles.DEFAULT_KEY:
        return []
    return [{"type": "agent_badge", "key": profile.key, "name": profile.name, "icon": profile.icon}]


def _cash_cards(data: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The cash forecast card (tiles and weekly chart). Never raises: the answer reaches the user without it."""
    try:
        from gemini_brain.agent.cash_card import cash_blocks
        return cash_blocks(data)
    except Exception as e:  # noqa: BLE001
        logger.warning("agent preview: cash card not built: %s", e, exc_info=True)
        return []


#: Shown under an answer when a write-only model (Gemma 4) could not write it and the planner's answer is shown instead.
WRITER_FALLBACK = "\n\n_{writer} could not write this answer ({why}), so {planner} wrote it._"
_WRITER_WHY = {"busy": "it is busy right now", "too_slow": "it ran out of time", "no_time": "there was no time left",
               "too_large": "the data was too large for it", "empty": "it returned nothing",
               "error": "it returned an error", "nothing_to_write_from": "there was nothing to write from"}


def writer_note(model: Any, writer: Optional[Dict[str, Any]]) -> str:
    """The line under an answer whose write-only model fell back to the planner; empty otherwise."""
    planner = model.planner() if hasattr(model, "planner") else None
    if planner is None or not writer or writer.get("used"):
        return ""
    return WRITER_FALLBACK.format(writer=model.label, planner=planner.label,
                                  why=_WRITER_WHY.get(str(writer.get("reason")), "it was not available"))


def _answer_model_id(model: Any, result: Any) -> str:
    """The model id that wrote the answer: the planner's when a write-only model fell back."""
    planner = model.planner() if hasattr(model, "planner") else None
    writer = getattr(result, "final_writer", None) or {}
    if planner is not None and not writer.get("used"):
        return planner.bedrock_id()
    return model.bedrock_id()


def _policy(model: Any, route: str, *, picker: bool, profile: Any = None,
            writer: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """The answer strip's model chip. Without a picker it keeps the product name (a specialist's name when one
    answered). With one, law answers say so: they come from the knowledge base's own model whatever was picked.
    A write-only model (Gemma 4) names both: "Gemma 4 26B · figures by Claude Sonnet 5", or the planner alone when
    it wrote the answer."""
    from gemini_brain.agent import profiles
    planner = model.planner() if hasattr(model, "planner") else None
    model_label = model.label
    if planner is not None and route != "law":
        model_label = (f"{model.label} · figures by {planner.label}" if (writer or {}).get("used")
                       else planner.label)
    if profile is not None and profile.key != profiles.DEFAULT_KEY:
        label = profile.name if not picker else f"{profile.name} · {model_label}"
    elif not picker:
        label = PRIMARY_LABEL
    elif route == "law":
        label = f"{PRIMARY_LABEL} · UAE VAT law"
    else:
        label = model_label
    return {"model": model.key, "model_label": label, "auto": False}


def _status_and_notice(result: Any) -> tuple:
    """The response status and the notice card for it, as the current path shows them:
    a timeout, a failed answer, or figures Cube could not return."""
    from gemini_brain.agent.tools import FIGURES_UNAVAILABLE
    from gemini_brain.resilience.envelope import build_notice
    if result.status == "deadline":
        return "degraded", build_notice("UPSTREAM_TIMEOUT", subject="your figures")
    if result.status != "ok":
        # The agent failed before answering: no table or figures are shown, so the notice must not promise any.
        return "failed", build_notice("ANSWER_FAILED", subject="your answer")
    if any(call.get("error") == FIGURES_UNAVAILABLE for call in result.tool_calls):
        return "partial", build_notice(UNAVAILABLE, subject="your figures")
    return "ok", None


def _org_chips(orgs: List[int], meta: Dict[int, Dict[str, Any]], *, figures_failed: bool) -> List[Dict[str, Any]]:
    """The organizations a multi-organization answer covers, for the chips above it."""
    if len(orgs) < 2:
        return []
    return [{"id": o, "name": (meta.get(o) or {}).get("name") or f"Organization {o}",
             "currency": (meta.get(o) or {}).get("currency") or "", "status": "failed" if figures_failed else "ok"}
            for o in orgs]


def _context_window(session_id: Optional[str], usage: Dict[str, Any], db_name: str) -> Optional[Dict[str, Any]]:
    """Set the chat's context-window meter to how full the model's context was on this answer:
    the largest single model call (its whole prompt, cached or not, and its output)."""
    if not session_id:
        return None
    try:
        from gemini_brain.memory.context_window import set_context_window_usage
        held = usage.get("context_tokens")
        if held is None:  # an older adapter: the uncached and cached prompt plus the output, over the calls
            held = sum(int(usage.get(k) or 0) for k in
                       ("input_tokens", "cache_read_tokens", "cache_write_tokens", "output_tokens"))
            held //= max(1, int(usage.get("llm_calls") or 1))
        return set_context_window_usage(session_id, int(held), db_name=db_name)
    except Exception as e:  # noqa: BLE001 - the meter is a convenience
        logger.warning("agent preview: context-window meter not updated: %s", e)
        return None


def _start_traces() -> tuple:
    """Collect this answer's Cube calls (API trace card) and model calls (LLM trace card), as the other paths do."""
    import uuid
    rid = str(uuid.uuid4())
    try:
        from gemini_brain.observability.api_tracer import start_api_trace
        from gemini_brain.observability.llm_tracer import start_llm_trace
        start_api_trace(trace_id=rid)
        start_llm_trace(trace_id=rid)
    except Exception as e:  # noqa: BLE001 - traces are diagnostics only
        logger.debug("agent preview: traces not started: %s", e)
    return rid, {}


def _collect_traces(rid: str) -> Dict[str, List[Dict[str, Any]]]:
    out: Dict[str, List[Dict[str, Any]]] = {}
    try:
        from gemini_brain.observability.api_tracer import clear_api_trace, get_api_traces
        from gemini_brain.observability.llm_tracer import clear_llm_trace, get_llm_traces
        out = {"api": get_api_traces(trace_id=rid), "llm": get_llm_traces(trace_id=rid)}
        clear_api_trace(trace_id=rid)
        clear_llm_trace(trace_id=rid)
    except Exception as e:  # noqa: BLE001
        logger.debug("agent preview: traces not collected: %s", e)
    return out


def _audit(data: Sequence[Dict[str, Any]], docs: Sequence[Any], *, user_id: int, session_id: Optional[str],
           orgs: Sequence[int]) -> None:
    """The audit lines of this turn: each VAT review that ran, and each attached file with order-like text. Never raises."""
    try:
        from gemini_brain.agent import audit
        from gemini_brain.uploads.context import injection_flags
        for item in data or []:
            if item.get("tool") == "review_vat":
                audit.review_event(item, user_id=user_id, session_id=session_id, organization_ids=orgs)
        for d in docs or []:
            flags = injection_flags(d)
            if flags:
                audit.event("injection_in_file", user_id=user_id, session_id=session_id, organization_ids=list(orgs),
                            file_id=d.rec.id, file_kind=d.rec.kind, patterns=flags)
    except Exception as e:  # noqa: BLE001
        logger.warning("agent preview: audit not written: %s", e)


def _review_cards(data: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The card of what a VAT review found. Never raises: the answer reaches the user without it."""
    try:
        from gemini_brain.vat_review.blocks import review_blocks
        return review_blocks(data, links.document_links(data))
    except Exception as e:  # noqa: BLE001
        logger.warning("agent preview: review card not built: %s", e, exc_info=True)
        return []


def _form201_cards(data: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The card of what a VAT 201 draft found. Never raises: the answer reaches the user without it."""
    try:
        from gemini_brain.vat_return.blocks import form201_blocks
        return form201_blocks(data, links.document_links(data))
    except Exception as e:  # noqa: BLE001
        logger.warning("agent preview: form 201 card not built: %s", e, exc_info=True)
        return []


def _without_tables(text: str, data: Sequence[Dict[str, Any]] = ()) -> str:
    try:
        from gemini_brain.vat_review.blocks import plain_rule_names, without_tables
        return plain_rule_names(without_tables(text, data)) or text
    except Exception as e:  # noqa: BLE001
        logger.warning("agent preview: tables not removed: %s", e)
        return text


def with_chart_request(delivery: Any, request: Optional[Dict[str, Any]]) -> Any:
    """The delivery plus the chart the model asked for with make_chart (agent/chart_tool.py); the wording's own
    delivery wins where it already names a chart kind. Unchanged when the model asked for none."""
    if not request:
        return delivery
    from gemini_brain.artifacts.delivery import Delivery
    if delivery is None or delivery.mode == "none":
        return Delivery(mode="chart", chart_hint=request.get("chart_type"))
    if delivery.wants_chart:
        return delivery if delivery.chart_hint or not request.get("chart_type") else Delivery(
            mode=delivery.mode, format=delivery.format, chart_hint=request["chart_type"])
    return Delivery(mode="both", format=delivery.format, chart_hint=request.get("chart_type"))


def attachment(question: str, delivery: Any = None) -> Optional[str]:
    """What _files will attach ("chart", "XLSX file", ...), so the model is told the truth about it.
    `delivery`: the one delivery_for chose; else the question alone decides."""
    if delivery is None:
        delivery = delivery_for(question)
    if delivery is None or delivery.mode == "none":
        return None
    if delivery.wants_file and delivery.format:
        from gemini_brain.artifacts.delivery import named_formats
        names = list(dict.fromkeys([delivery.format] + named_formats(question)))
        files = " and ".join(n.upper() for n in names) + (" files" if len(names) > 1 else " file")
        return files + (" and chart" if delivery.wants_chart else "")
    return "chart" if delivery.wants_chart else "file"


#: The VAT 201 box statuses as the card shows them, for the exported file.
_STATUS_WORDS = {"from_books": "From books", "approximate": "Approximate", "not_in_books": "Not in books",
                 "candidates_only": "To confirm", "needs_emirate": "Needs emirate", "incomplete": "Incomplete",
                 "unavailable": "Not available"}


#: The person asked about the ledger itself, so its rows are the answer and not a check behind it.
_LEDGER_ASKED = re.compile(r"\b(?:ledgers?|journals?|postings?|debits?|credits?|accounts?|source types?)\b", re.IGNORECASE)


def _from_view(item: Dict[str, Any], view: str) -> bool:
    rows = (item.get("result") or {}).get("rows") or []
    return bool(rows) and isinstance(rows[0], dict) and any(str(key).startswith(view + ".") for key in rows[0])


def _without_margin_twin(items: List[Dict[str, Any]], question: str) -> List[Dict[str, Any]]:
    """The agent may read the statement and its margins in two calls over the same months. The file is the
    statement, unless the question is about margins."""
    if re.search(r"\bmargins?\b", question or "", re.IGNORECASE):
        return items

    def size(item: Dict[str, Any], *keys: str) -> int:
        rows = (item.get("result") or {}).get("rows") or []
        return len(rows) if _from_view(item, "pnl") and all(any(k in r for r in rows) for k in keys) else 0
    statement = max((size(i, "pnl.revenue", "pnl.net_profit") for i in items), default=0)
    return [i for i in items if not (0 < size(i) <= statement and not size(i, "pnl.net_profit"))]


def _without_ledger_check(data: Sequence[Dict[str, Any]], question: str) -> List[Dict[str, Any]]:
    """A profit and loss answer also reads the ledger by account and source type, to check for posting errors
    (agent/prompt.py). That check has more rows than the statement, but the file is about the statement."""
    items = _without_margin_twin(list(data or []), question)
    if _LEDGER_ASKED.search(question or "") or not any(_from_view(i, "pnl") for i in items):
        return items
    return [i for i in items if not _from_view(i, "ledger")]


def export_rows(data: Sequence[Dict[str, Any]], question: str = "") -> List[Dict[str, Any]]:
    """The rows a file or chart is built from: the figure-tool result with the most rows, with plain column names.
    The ledger check behind a profit and loss answer is left out unless `question` is about the ledger."""
    data = _without_ledger_check(data, question)
    from gemini_brain.files import export as file_export
    for item in reversed(list(data or [])):   # a file check or statement result is what the person means by "that"
        mine = file_export.rows_of(item.get("tool"), item.get("result") or {})
        if mine:
            return mine
    best: List[Dict[str, Any]] = []
    for item in data or []:
        result = item.get("result") or {}
        if item.get("tool") == "cash_forecast":
            rows = [{"organization": org.get("organization_name"), "currency": org.get("currency"), **week}
                    for org in result.get("organizations") or [] for week in org.get("weeks") or []]
        elif item.get("tool") == "vat_201_draft":
            rows = [{**r, "status": _STATUS_WORDS.get(r.get("status"), r.get("status"))} for r in result.get("rows") or []]
        else:
            rows = [_plain(r) for r in result.get("rows") or []]
            granularity = (item.get("input") or {}).get("granularity")
            for row in rows:
                if granularity in row:
                    row[granularity] = period_label(row[granularity], granularity)
                    row.pop("transaction_date", None)  # the same date as the bucket, before it was labelled
        if rows and len(rows) >= len(best):
            best = rows
    return best


def period_label(value: Any, granularity: str) -> Any:
    """A time bucket as people write it: 2026-03-01 by month is "Mar 2026", by quarter "Q1 2026"."""
    import datetime as dt
    try:
        day = dt.date.fromisoformat(str(value)[:10])
    except ValueError:
        return value
    if granularity == "month":
        return day.strftime("%b %Y")
    if granularity == "quarter":
        return f"Q{(day.month - 1) // 3 + 1} {day.year}"
    if granularity == "year":
        return str(day.year)
    if granularity == "week":
        return "Week of " + day.strftime("%d %b %Y")
    return day.isoformat()


def _plain(row: Dict[str, Any]) -> Dict[str, Any]:
    """'pnl.revenue' -> 'revenue', 'pnl.transaction_date.month' -> 'month'; the organization id is dropped."""
    out: Dict[str, Any] = {}
    for key, value in row.items():
        name = str(key).split(".")[-1]
        if name != "organization_id":
            out[name] = value
    return out


def _files(question: str, result: Any, orgs: List[int], meta: Dict[int, Dict[str, Any]], *, user_id: int,
           session_id: Optional[str], answer_text: str, delivery: Any = None,
           documents: Sequence[Any] = (), title: Optional[str] = None) -> List[Dict[str, Any]]:
    """Chart, canvas and download blocks when the user asked for a file or a chart; [] otherwise. Never raises.
    `title`: the files' title (an agent's Run now); None makes it from the question."""
    try:
        delivery = delivery if delivery is not None else delivery_for(question)
        if delivery is None or delivery.mode == "none":
            return []
        from gemini_brain.artifacts.attach import attach_delivery
        rows = export_rows(list(getattr(result, "data", None) or []) + list(getattr(result, "file_results", None) or []),
                           question)
        if not rows and documents:  # nothing from the books to draw: use the figures of the attached files
            from gemini_brain.uploads.blocks import file_rows
            rows = file_rows(documents)
        single = orgs[0] if len(orgs) == 1 else None
        return attach_delivery(
            question, rows, [], status="ok" if rows else "empty", user_id=user_id, organization_id=single,
            session_id=session_id, org_name=(meta.get(single) or {}).get("name") if single else None,
            answer_text=answer_text, delivery=delivery, title=title,
        )
    except Exception as e:  # noqa: BLE001 - the answer still reaches the user without the file
        logger.warning("agent preview: file not built: %s", e, exc_info=True)
        return []


@dataclass
class Thread:
    """What the agent may use from the chat thread: earlier messages, what its turns queried, the previous
    turn's chart or file request, and figures earlier turns fetched (for the verifier)."""
    messages: List[Dict[str, Any]] = field(default_factory=list)
    specs: List[Dict[str, Any]] = field(default_factory=list)
    delivery: Optional[Dict[str, Any]] = None
    figures: List[float] = field(default_factory=list)
    #: Where figures of earlier turns came from (history.earlier_evidence).
    evidence: List[Dict[str, Any]] = field(default_factory=list)
    model_key: Optional[str] = None
    agent_key: Optional[str] = None
    #: Files attached earlier in this thread that still exist: id -> short summary (uploads.context.state_entry).
    documents: Dict[str, Dict[str, Any]] = field(default_factory=dict)


def usable_session_id(session_id: Optional[str]) -> Optional[str]:
    """The thread id, or None when it is not a UUID. Threads are stored by UUID, so any other id
    (an old client's "chat-<ms>") can neither be read nor saved: the answer runs as a new chat."""
    if not session_id:
        return None
    from gemini_brain.memory.session_memory import is_valid_uuid
    if is_valid_uuid(session_id):
        return session_id
    logger.warning("agent preview: session_id %r is not a UUID; the thread's history is neither read nor saved",
                   str(session_id)[:64])
    return None


def thread_context(session_id: Optional[str], organization_ids: Sequence[int], user_id: int,
                   db_name: str = "") -> Thread:
    """The thread's context for this request; empty for a new chat. A thread owned by another user, or kept
    for another set of organizations, gives nothing: its history and figures never reach this answer."""
    if not session_id:
        return Thread()
    from gemini_brain.agent import history
    from gemini_brain.memory.session_memory import get_history_by_session, get_session_record, session_scope
    try:
        record = get_session_record(session_id, db_name=db_name)
    except Exception as e:  # noqa: BLE001 - answer without history rather than fail
        logger.warning("agent preview: thread %s not read: %s", session_id, e)
        return Thread()
    if not record:
        return Thread()
    if record.get("user_id") is not None and int(record["user_id"]) != int(user_id):
        logger.warning("agent preview: thread %s belongs to another user; its history is not used", session_id)
        return Thread()
    stored = session_scope(record)
    if stored and stored != sorted(int(o) for o in organization_ids):
        logger.warning("agent preview: thread %s is kept for organizations %s, not %s; its history is not used",
                       session_id, stored, sorted(organization_ids))
        return Thread()
    state = record.get("conversation_state") or {}
    try:
        messages = get_history_by_session(session_id, limit=history.FETCH_MESSAGES, db_name=db_name)
    except Exception as e:  # noqa: BLE001
        logger.warning("agent preview: no history for %s: %s", session_id, e)
        messages = []
    remembered = _remembered_documents(state)
    figures = history.earlier_figures(state) + [
        float(e[k]) for e in remembered.values() for k in ("subtotal", "tax", "total") if isinstance(e.get(k), (int, float))]
    return Thread(messages=list(messages or []), specs=list(state.get(history.STATE_KEY) or []),
                  delivery=state.get(history.DELIVERY_KEY), figures=figures,
                  evidence=history.earlier_evidence(state) if settings.figure_sources_enabled else [],
                  model_key=state.get(MODEL_STATE_KEY), agent_key=state.get(AGENT_STATE_KEY), documents=remembered)


def record_turn(session_id: str, question: str, tool_calls: Sequence[Dict[str, Any]], delivery: Any = None,
                data: Optional[Sequence[Dict[str, Any]]] = None, db_name: str = "",
                model_key: Optional[str] = None, documents: Optional[Sequence[Any]] = None,
                agent_key: Optional[str] = None) -> None:
    """Save what this turn queried, its chart or file request, the figures it fetched and the model that
    answered, for later turns."""
    try:
        from gemini_brain.agent import history
        from gemini_brain.memory.session_memory import get_state_by_session, update_state_by_session
        state = dict(get_state_by_session(session_id, db_name=db_name) or {})
        state = history.add_spec(state, question, tool_calls)
        state = history.add_figures(state, data or [])
        if settings.figure_sources_enabled:
            state = history.add_evidence(state, data or [])
        state[history.DELIVERY_KEY] = _delivery_state(delivery)
        if model_key:
            state[MODEL_STATE_KEY] = model_key
        if agent_key:
            state[AGENT_STATE_KEY] = agent_key
        if documents:
            from gemini_brain.uploads import context as upload_context
            state = upload_context.add_to_state(state, documents)
        update_state_by_session(session_id, state, db_name=db_name)
    except Exception as e:  # noqa: BLE001 - later turns only lose some context
        logger.warning("agent preview: turn context not saved for %s: %s", session_id, e)


def delivery_for(question: str, thread: Optional[Thread] = None) -> Any:
    """The chart or file this answer gets: the one the question names, or the previous turn's for a
    follow-up that reshapes it ("add net profit to it"). None when the check itself fails."""
    try:
        from gemini_brain.artifacts.delivery import carry_delivery
        return carry_delivery(question, thread.delivery if thread else None)
    except Exception as e:  # noqa: BLE001
        logger.debug("agent preview: delivery not detected: %s", e)
        return None


def _delivery_state(delivery: Any) -> Optional[Dict[str, Any]]:
    if delivery is None or getattr(delivery, "mode", "none") == "none":
        return None
    from gemini_brain.artifacts.delivery import as_state
    return as_state(delivery)


def _document_context(docs: Sequence[Any], thread: "Thread", meta: Dict[int, Dict[str, Any]],
                      orgs: Sequence[int]) -> tuple:
    """(prompt block, ids read_document may serve, verifier evidence) for this question's files and the
    thread's earlier ones. ("", (), []) when the chat has no files."""
    if not docs and not thread.documents:
        return "", (), []
    from gemini_brain.uploads import context as upload_context
    names = upload_context.own_names(meta, orgs)
    block = upload_context.prompt_block(docs, names, earlier=thread.documents)
    ids = tuple(dict.fromkeys([d.rec.id for d in docs] + list(thread.documents)))
    return block, ids, upload_context.evidence(docs, thread.documents)


def _remembered_documents(state: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    try:
        from gemini_brain.uploads import context as upload_context
        return upload_context.remembered(state)
    except Exception as e:  # noqa: BLE001 - the thread still answers without its file summaries
        logger.warning("agent preview: remembered files not read: %s", e)
        return {}


def _document_cards(docs: Sequence[Any]) -> List[Dict[str, Any]]:
    """A card per file of this question, under the answer. [] when there are none or the cards cannot be built."""
    if not docs:
        return []
    try:
        from gemini_brain.uploads.blocks import documents_block
        block = documents_block(docs)
        return [block] if block else []
    except Exception as e:  # noqa: BLE001 - the answer is complete without the cards
        logger.warning("agent preview: file cards not built: %s", e)
        return []


def _chips(docs: Sequence[Any]) -> Dict[str, Any]:
    from gemini_brain.uploads import context as upload_context
    return upload_context.chips(docs)


def _mark_attached(docs: Sequence[Any]) -> None:
    """The files were sent with a question: from now on they live as long as the thread."""
    try:
        from gemini_brain.uploads import store
        store.mark_attached([d.rec.id for d in docs])
    except Exception as e:  # noqa: BLE001 - an unmarked draft only expires early
        logger.warning("agent preview: attachments not marked as sent: %s", e)


def _log_documents(docs: Sequence[Any]) -> Optional[List[Dict[str, Any]]]:
    return [{"id": d.rec.id, "kind": d.rec.kind, "type": d.extract.document_type, "source": d.payload.get("source"),
             "cost_usd": (d.payload.get("usage") or {}).get("cost_usd"),
             "checks_failed": d.rec.checks_failed} for d in docs] or None


def _save_turn(session_id: str, user_id: int, orgs: List[int], question: str, text: str, db_name: str,
               blocks: Optional[List[Dict[str, Any]]] = None,
               user_blocks: Optional[List[Dict[str, Any]]] = None, incognito: bool = False) -> bool:
    """Save the question and answer to the thread. False when the turn was not saved."""
    try:
        from gemini_brain.memory.session_memory import ensure_session, save_message_by_session
        scope = {"organization_ids": orgs} if len(orgs) > 1 else {"organization_id": orgs[0] if orgs else None}
        if not ensure_session(session_id, user_id, db_name=db_name, **scope):
            logger.warning("agent preview: session %s refused this scope; turn not saved", session_id)
            return False
        if incognito:
            from gemini_brain.memory.session_memory import mark_incognito
            mark_incognito(session_id, user_id, db_name=db_name)
        if user_blocks:  # the file chips, so the thread shows them when it is reopened
            save_message_by_session(session_id, "user", question, db_name=db_name, blocks=user_blocks)
        else:
            save_message_by_session(session_id, "user", question, db_name=db_name)
        save_message_by_session(session_id, "assistant", text, db_name=db_name)
        if blocks:
            from gemini_brain.memory.session_memory import update_last_assistant_blocks
            update_last_assistant_blocks(session_id, blocks, db_name=db_name)
        return True
    except Exception as e:  # noqa: BLE001 - the answer still reaches the user
        logger.warning("agent preview: could not save turn to %s: %s", session_id, e)
        return False


def privacy_block(result: Any) -> Optional[Dict[str, Any]]:
    """The privacy badge under an answer (PII_MODE=on, PII_BADGE=on): how many names and identifiers this request
    hid from the model, the placeholders in this question and answer with their real values, and the question and
    answer as the model saw them. It shows the user only their own question and answer; it is saved with the turn,
    so the badge is still there when the chat is reopened."""
    view = getattr(result, "ai_view", None) or {}
    if not view or (settings.pii_badge or "on").strip().lower() != "on":
        return None
    return {"type": "privacy", "total_hidden": int(view.get("total_hidden") or 0), "hidden": view.get("hidden") or {},
            "items": view.get("items") or [], "question": view.get("question") or "", "answer": view.get("answer") or ""}
