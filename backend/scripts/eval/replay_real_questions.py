"""
replay_real_questions.py — Replay real chat questions through the agent.

Runs every case in tests/data/real_questions.json (or --cases, e.g. the golden
set) through the agent the /query route uses, against the configured Cube and
Bedrock.

Follow-up cases replay inside the conversation of the case they follow. Thread
memory is kept in this process only: nothing is written to the chat tables.

For every case the reference Cube queries in "expect" are run directly (ledger
basis in "ref", the document basis in "alt"), and the
answer is checked for those figures. The figure check is a screen, not the
grade: answers are read and graded by hand from the Markdown sheet.

Costs real Bedrock calls: about one to four per case.

Usage (from backend/, on a host that reaches Cube):
  .venv/bin/python scripts/eval/replay_real_questions.py
  .venv/bin/python scripts/eval/replay_real_questions.py --cases tests/data/golden_accounting.json
  .venv/bin/python scripts/eval/replay_real_questions.py --only r080,r081 --out /tmp/replay
  .venv/bin/python scripts/eval/replay_real_questions.py --cases tests/data/followup_chains.json
  .venv/bin/python scripts/eval/replay_real_questions.py --model haiku-4.5   (a picker model, not the default)

For the follow-up chains, each turn is also checked for the context it should carry ("carry": the tool
call it should make), for asking instead of guessing ("asks"), and for the file or chart the thread asked
for ("file"). These are screens too.
"""
from __future__ import annotations

import argparse
import datetime
import json
import re
import sys
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

_BACKEND_ROOT = Path(__file__).resolve().parents[2]
for path in (_BACKEND_ROOT / "src", _BACKEND_ROOT):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

from gemini_brain.config.settings import settings  # noqa: E402
from gemini_brain.memory import session_memory  # noqa: E402
from gemini_brain.semantic import cube_client, periods  # noqa: E402
from gemini_brain.db.connection import get_connection  # noqa: E402

CASES_FILE = _BACKEND_ROOT / "tests" / "data" / "real_questions.json"
CASE_TIMEOUT_SECONDS = 150
REFUSAL_WORDS = ("not available", "isn't available", "is not tracked", "not tracked", "don't have", "do not have",
                 "no data", "not recorded", "cannot", "can't", "unable", "not supported", "no figure", "not hold")


# ── Thread memory in this process only ───────────────────────────────────────

class _MemoryStore:
    """Stands in for the session_memory functions the agent calls."""

    def __init__(self) -> None:
        self.messages: Dict[str, List[Dict[str, Any]]] = {}
        self.state: Dict[str, Dict[str, Any]] = {}
        self.scope: Dict[str, List[int]] = {}

    def ensure_session(self, session_id, user_id, organization_id=None, db_name="", organization_ids=None):
        self.messages.setdefault(session_id, [])
        self.scope.setdefault(session_id, sorted(organization_ids or ([organization_id] if organization_id else [])))
        return True

    def save_message_by_session(self, session_id, role, content, db_name="", blocks=None):
        self.messages.setdefault(session_id, []).append({"role": role, "content": content})

    def get_history_by_session(self, session_id, limit=10, db_name=""):
        return [dict(m) for m in self.messages.get(session_id, [])[-limit:]]

    def count_messages_by_session(self, session_id, db_name=""):
        return len(self.messages.get(session_id, []))

    def get_first_user_message_by_session(self, session_id, db_name=""):
        return next((m["content"] for m in self.messages.get(session_id, []) if m["role"] == "user"), "")

    def get_state_by_session(self, session_id, db_name=""):
        return dict(self.state.get(session_id, {}))

    def update_state_by_session(self, session_id, new_state, db_name=""):
        self.state[session_id] = dict(new_state or {})

    def get_session_record(self, session_id, db_name=""):
        if session_id not in self.messages:
            return None
        return {"id": session_id, "user_id": 0, "organization_id": None, "name": None,
                "conversation_state": self.state.get(session_id, {}), "organization_ids": self.scope.get(session_id, [])}

    @staticmethod
    def update_last_assistant_blocks(*args, **kwargs):
        return None

    @staticmethod
    def verify_session_ownership(*args, **kwargs):
        return True


def install_memory_store() -> _MemoryStore:
    store = _MemoryStore()
    from gemini_brain.memory import context_window
    modules = (session_memory, context_window)
    names = ("ensure_session", "save_message_by_session", "get_history_by_session", "count_messages_by_session",
             "get_first_user_message_by_session", "get_state_by_session", "update_state_by_session",
             "get_session_record", "update_last_assistant_blocks", "verify_session_ownership")
    for module in modules:
        for name in names:
            if hasattr(module, name):
                setattr(module, name, getattr(store, name))
    return store


# ── Reference figures from Cube ──────────────────────────────────────────────

_TIME = {"pnl": "pnl.transaction_date", "sales": "sales.document_date", "purchases": "purchases.document_date",
         "vat": "vat.document_date", "balance_sheet": "balance_sheet.transaction_date"}


#: Relative dates in reference specs, resolved on the day of the run: {today}, {today+3},
#: {week_start} (Monday), {week_end} (Sunday), each with an optional +/- day offset.
_DATE_TOKEN = re.compile(r"^\{(today|week_start|week_end)([+-]\d+)?\}$")


def _resolve(value: Any, today: datetime.date) -> str:
    m = _DATE_TOKEN.match(str(value))
    if not m:
        return str(value)
    base = {"today": today,
            "week_start": today - datetime.timedelta(days=today.weekday()),
            "week_end": today + datetime.timedelta(days=6 - today.weekday())}[m.group(1)]
    return (base + datetime.timedelta(days=int(m.group(2) or 0))).isoformat()


def _date(value: str, today: datetime.date) -> datetime.date:
    return today if value == "today" else datetime.date.fromisoformat(_resolve(value, today))


def _range(period: Any, today: datetime.date) -> Tuple[datetime.date, datetime.date]:
    if isinstance(period, list):
        return _date(period[0], today), _date(period[1], today)
    if period == "same_period_last_year":
        return datetime.date(today.year - 1, 1, 1), today.replace(year=today.year - 1)
    return periods.resolve({"preset": period or "ytd"}, today)


def cube_query(spec: Dict[str, Any], today: datetime.date) -> Dict[str, Any]:
    """The Cube query for a reference spec. Written apart from query_metrics on purpose."""
    v = spec["view"]
    dims = [f"{v}.organization_id", f"{v}.organization_name", f"{v}.currency"]
    if v == "balance_sheet":
        dims.append("balance_sheet.account_currency")
    dims += [f"{v}.{d}" for d in spec.get("group_by", []) if f"{v}.{d}" not in dims]
    query: Dict[str, Any] = {
        "measures": [f"{v}.{m}" for m in spec["measures"]],
        "dimensions": dims,
        "filters": [{"member": f"{v}.{m}", "operator": op, "values": [_resolve(x, today) for x in vals]}
                    for m, op, vals in spec.get("filters", [])],
        "limit": spec.get("limit", 500),
    }
    if v == "balance_sheet":
        as_of = _date(spec.get("as_of", "today"), today)
        query["timeDimensions"] = [{"dimension": _TIME[v], "dateRange": ["1900-01-01", as_of.isoformat()]}]
    elif v in _TIME:
        start, end = _range(spec.get("period"), today)
        td: Dict[str, Any] = {"dimension": _TIME[v], "dateRange": [start.isoformat(), end.isoformat()]}
        if spec.get("granularity"):
            td["granularity"] = spec["granularity"]
        query["timeDimensions"] = [td]
    if spec.get("order"):
        query["order"] = {f"{v}.{spec['order'][0]}": spec["order"][1]}
    return query


def reference(spec: Dict[str, Any], orgs: List[int], today: datetime.date) -> Dict[str, Any]:
    query = cube_query(spec, today)
    scope = spec.get("orgs") or orgs
    try:
        result = cube_client.load(query, organization_ids=scope, subject="replay-real-questions",
                                  deadline=time.monotonic() + 60)
        rows = [{k.split(".", 1)[1]: (str(val) if val is not None else None) for k, val in r.items()} for r in result.rows]
        return {"spec": spec, "rows": rows}
    except Exception as e:  # one bad reference must not stop the replay
        return {"spec": spec, "error": f"{type(e).__name__}: {e}"}


# ── Figure screen ────────────────────────────────────────────────────────────

_NUMBER = re.compile(r"(-?\d[\d,]*(?:\.\d+)?)\s*(billion|bn|million|mn|m|thousand|k)?(?![a-z])", re.I)
_SCALE = {"billion": 1e9, "bn": 1e9, "million": 1e6, "mn": 1e6, "m": 1e6, "thousand": 1e3, "k": 1e3}


def numbers_in(text: str) -> List[Tuple[float, bool]]:
    """(absolute value, abbreviated) for every number in the text."""
    out = []
    for m in _NUMBER.finditer(text or ""):
        try:
            value = float(m.group(1).replace(",", ""))
        except ValueError:
            continue
        scale = _SCALE.get((m.group(2) or "").lower())
        out.append((abs(value * scale) if scale else abs(value), bool(scale)))
    return out


def _found(target: float, pct: bool, found: List[Tuple[float, bool]]) -> bool:
    t = abs(target)
    for value, abbreviated in found:
        if pct:
            if abs(value - t) <= 0.15:
                return True
        elif abs(value - t) <= (0.015 * t if abbreviated else max(1.0, 0.002 * t)):
            return True
    return False


def figure_screen(refs: List[Dict[str, Any]], answer: str) -> Optional[Dict[str, Any]]:
    """Share of the reference figures (largest 25 per query, zeros skipped) that appear in the answer."""
    found = numbers_in(answer)
    hits = total = 0
    for ref in refs:
        targets = []
        for row in ref.get("rows") or []:
            for m in ref["spec"]["measures"]:
                raw = row.get(m)
                if raw is None:
                    continue
                value = float(raw)
                if abs(value) >= 0.01:
                    targets.append((value, m.endswith("_pct") or m == "current_ratio"))
        targets.sort(key=lambda t: -abs(t[0]))
        for value, pct in targets[:25]:
            total += 1
            hits += _found(value, pct, found)
    return {"hits": hits, "total": total, "share": round(hits / total, 2)} if total else None


# ── Follow-up checks (tests/data/followup_chains.json) ───────────────────────

_FIGURE_TOOLS = ("query_metrics", "list_documents", "cash_forecast")


def _member(name: Any) -> str:
    """'sales.customer_name' and 'customer_name' compare equal."""
    return str(name).split(".")[-1]


def _data_calls(calls: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return [c for c in calls if c.get("ok") and c.get("name") in _FIGURE_TOOLS]


def _period_ok(expected: Any, given: Any, today: datetime.date) -> bool:
    given = given if isinstance(given, dict) else {}
    if isinstance(expected, str) and given.get("preset") == expected:
        return True
    try:
        start, end = _range(expected, today)
    except Exception:  # noqa: BLE001 - an unknown preset in the spec matches nothing
        return False
    return given.get("start") == start.isoformat() and given.get("end") == end.isoformat()


def carry_mismatches(expected: Dict[str, Any], call: Dict[str, Any], today: datetime.date) -> List[str]:
    """What differs between one acceptable call in expect.carry and one tool call; [] when it matches."""
    if call.get("name") != expected.get("tool"):
        return ["tool"]
    given = call.get("input") or {}
    out: List[str] = []
    for key in ("view", "type", "granularity"):
        if key in expected and given.get(key) != expected[key]:
            out.append(key)
    measures = {_member(m) for m in given.get("measures") or []}
    if expected.get("measures") and expected["measures"] != ["*"] and not set(expected["measures"]) <= measures:
        out.append("measures")
    if "period" in expected and not _period_ok(expected["period"], given.get("period"), today):
        out.append("period")
    group_by = {_member(g) for g in given.get("group_by") or []}
    if not set(expected.get("group_by") or []) <= group_by:
        out.append("group_by")
    if set(expected.get("not_group_by") or []) & group_by:
        out.append("not_group_by")
    filters = given.get("filters") or []
    for member, operator, values in expected.get("filters") or []:
        if not any(_member(f.get("member")) == member
                   and operator in ("*", f.get("operator"))
                   and (values == "*" or sorted(map(str, values)) == sorted(map(str, f.get("values") or [])))
                   for f in filters if isinstance(f, dict)):
            out.append(f"filter {member}")
    stale = {_member(f.get("member")) for f in filters if isinstance(f, dict)} & set(expected.get("not_filters") or [])
    out += [f"stale filter {m}" for m in sorted(stale)]
    if "limit" in expected and given.get("limit") != expected["limit"]:
        out.append("limit")
    return out


def carry_check(alternatives: List[Dict[str, Any]], calls: List[Dict[str, Any]], today: datetime.date) -> Dict[str, Any]:
    """Did the turn carry the earlier context into its query? One acceptable call must match a successful call;
    an alternative with tool None passes when the turn made no figure call."""
    data = _data_calls(calls)
    best: Optional[List[str]] = None
    for expected in alternatives:
        if expected.get("tool") is None:
            if not data:
                return {"ok": True, "matched": "no call"}
            continue
        for call in data:
            missing = carry_mismatches(expected, call, today)
            if not missing:
                return {"ok": True, "matched": expected.get("view") or expected.get("type")}
            if best is None or len(missing) < len(best):
                best = missing
    return {"ok": False, "closest_misses": best if best is not None else ["no figure call"]}


def file_check(expected: str, got: Optional[str]) -> Dict[str, Any]:
    """Would the app attach the file or chart the thread asked for? `got`: what ask_agent says it attaches
    (preview.attachment of the delivery chosen for this turn of the thread)."""
    return {"ok": bool(got) and expected in got.lower(), "expected": expected, "got": got}


# ── Replay ───────────────────────────────────────────────────────────────────

#: Only "agent" is left; the name stays in report file names so runs compare across versions.
_PATH = "agent"
#: Picker model key to answer with (agent/models.py); the default model when empty.
_MODEL = ""
#: Offer the make_chart tool (--chart-tool), as CHART_TOOL_ENABLED does in the app.
_CHART_TOOL = False
_STORE: Optional[_MemoryStore] = None


def ask_agent(question: str, orgs: List[int], meta: Dict[int, Dict[str, Any]], session_id: Optional[str]) -> Dict[str, Any]:
    from gemini_brain.agent import preview
    from gemini_brain.agent.loop import run_agent
    # The thread context the app gives the agent (preview.thread_context), from this process's memory store.
    thread = preview.thread_context(session_id, orgs, 0) if session_id and _STORE else preview.Thread()
    delivery = preview.delivery_for(question, thread)
    from gemini_brain.agent import models as agent_models
    picked = agent_models.get(_MODEL) if _MODEL else None
    planner = picked.planner() if picked else None
    if planner is not None:  # write-only model (Gemma 4): the planner fetches, the picked model writes, as in the app
        model_ids = {"model_id": planner.bedrock_id(), "answer_model_id": planner.bedrock_id(),
                     "final_writer_id": picked.bedrock_id()}
    else:
        model_ids = {} if not picked or picked.key == agent_models.DEFAULT_KEY else {
            "model_id": picked.bedrock_id(), "answer_model_id": picked.bedrock_id()}
    result = run_agent(question, orgs, {o: meta[o] for o in orgs}, history=thread.messages, turn_specs=thread.specs,
                       earlier_figures=thread.figures, attachment=preview.attachment(question, delivery),
                       subject="replay-agent", chart_tool=_CHART_TOOL, **model_ids)
    # What the app attaches: the wording's delivery plus a chart the model asked for with make_chart.
    delivery = preview.with_chart_request(delivery, result.chart_request)
    if session_id and _STORE:
        _STORE.save_message_by_session(session_id, "user", question)
        _STORE.save_message_by_session(session_id, "assistant", result.answer)
        preview.record_turn(session_id, question, result.tool_calls, delivery, result.data)
    return {"answer": result.answer, "status": result.status, "token_usage": result.usage,
            "routing_info": {"path": "agent"}, "tool_calls": result.tool_calls, "verification": result.verification,
            "attachment": preview.attachment(question, delivery),
            "chart": bool(delivery is not None and delivery.wants_chart), "chart_request": result.chart_request,
            "final_writer": result.final_writer}


def ask(question: str, orgs: List[int], meta: Dict[int, Dict[str, Any]], session_id: Optional[str]) -> Dict[str, Any]:
    return ask_agent(question, orgs, meta, session_id)


def ask_with_timeout(*args: Any) -> Tuple[Optional[Dict[str, Any]], Optional[str], float]:
    box: Dict[str, Any] = {}

    def target() -> None:
        try:
            box["result"] = ask(*args)
        except Exception as e:  # noqa: BLE001
            box["error"] = f"{type(e).__name__}: {e}"

    t0 = time.time()
    worker = threading.Thread(target=target, daemon=True)
    worker.start()
    worker.join(CASE_TIMEOUT_SECONDS)
    elapsed = round(time.time() - t0, 1)
    if worker.is_alive():
        return None, f"timeout after {CASE_TIMEOUT_SECONDS}s", elapsed
    return box.get("result"), box.get("error"), elapsed


def _table_rows(result: Dict[str, Any]) -> List[Any]:
    """Rows of the table blocks shown under the answer."""
    rows: List[Any] = []
    for block in result.get("blocks") or []:
        if isinstance(block, dict):
            for key in ("rows", "data", "items"):
                if isinstance(block.get(key), list):
                    rows += block[key]
    return rows


def run_case(case: Dict[str, Any], meta: Dict[int, Dict[str, Any]], sessions: Dict[str, str],
             by_id: Dict[str, Dict[str, Any]], today: datetime.date) -> Dict[str, Any]:
    orgs = case["orgs"]
    # Every case gets a thread, as every chat in the app has one; single-organization follow-ups included.
    context = case.get("context") or []
    if context and context[-1] in sessions:
        session_id = sessions[context[-1]]
    else:
        session_id = str(uuid.uuid4())
        for cid in context:  # earlier turns not replayed yet: replay them into this thread first
            ask_with_timeout(by_id[cid]["question"], orgs, meta, session_id)
    sessions[case["id"]] = session_id

    result, error, elapsed = ask_with_timeout(case["question"], orgs, meta, session_id)
    result = result or {}
    answer = result.get("answer") or ""
    usage = result.get("token_usage") or {}
    routing = result.get("routing_info") or {}
    expect = case.get("expect") or {}

    # The UI shows the answer text and its table blocks; the figure screen reads both.
    tables = _table_rows(result)
    shown = answer + "\n" + json.dumps(tables, default=str)
    refs = [reference(s, orgs, today) for s in expect.get("ref", [])]
    alts = [reference(s, orgs, today) for s in expect.get("alt", [])]
    checks: Dict[str, Any] = {
        "status": result.get("status") or ("error" if error else None),
        "error": error,
        "figures_ledger": figure_screen(refs, shown),
        "figures_documents": figure_screen(alts, shown),
    }
    if expect.get("must_contain"):
        flat = answer.replace(" ", "")
        checks["must_contain"] = {s: s.replace(" ", "") in flat for s in expect["must_contain"]}
    if expect.get("must_refuse"):
        checks["says_unavailable"] = any(w in answer.lower() for w in REFUSAL_WORDS)
    if expect.get("kb"):
        checks["cites"] = bool(re.search(r"\[\d+\]", answer))
    if expect.get("carry"):
        checks["carry"] = carry_check(expect["carry"], result.get("tool_calls") or [], today)
    if expect.get("clarify"):
        checks["asks"] = "?" in answer and not _data_calls(result.get("tool_calls") or [])
    if "chart" in expect:  # a chart-intent case: did the answer get a chart, and no refusal
        said_no = bool(re.search(r"(can(?:no|')t|not able to|unable to) (?:generate|make|create|draw|show)[^.]*"
                                 r"(?:chart|graph|graphic|visual)", answer.lower()))
        checks["chart"] = {"ok": bool(result.get("chart")) == bool(expect["chart"]) and not (expect["chart"] and said_no),
                           "got": bool(result.get("chart")), "via_tool": bool(result.get("chart_request")),
                           "refused": said_no}
    if expect.get("file"):
        checks["file"] = file_check(expect["file"], result.get("attachment"))
    return {
        "id": case["id"], "kind": case["kind"], "orgs": orgs, "question": case["question"],
        "chain": case.get("chain"), "category": case.get("category"),
        "context": case.get("context") or [], "note": expect.get("note"),
        "seconds": elapsed, "llm_calls": usage.get("llm_calls"), "cost_usd": usage.get("cost_usd"),
        "input_tokens": usage.get("input_tokens"), "output_tokens": usage.get("output_tokens"),
        "cache_read_tokens": usage.get("cache_read_tokens"), "context_tokens": usage.get("context_tokens"),
        "path": routing.get("path"), "layout": routing.get("layout"),
        "checks": checks, "answer": answer, "tables": tables, "old_answer": case.get("old_answer"),
        "tool_calls": result.get("tool_calls"), "verification": result.get("verification"),
        "final_writer": result.get("final_writer"), "references": refs, "alternatives": alts,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--cases", default=str(CASES_FILE))
    parser.add_argument("--only", default="", help="Comma-separated case ids")
    parser.add_argument("--out", default=str(Path(__file__).parent), help="Directory for the report")
    parser.add_argument("--model", default="", help="Picker model key to answer with, e.g. haiku-4.5 "
                                                     "(agent/models.py); default: the default model")
    parser.add_argument("--chart-tool", action="store_true", help="Offer the make_chart tool (CHART_TOOL_ENABLED)")
    parser.add_argument("--pause", type=float, default=0.0,
                        help="Seconds to wait between cases (models with a per-minute token quota, e.g. Gemma 4)")
    parser.add_argument("--path", choices=("agent",), default="agent",
                        help="Answer path to replay; only the agent is left")
    args = parser.parse_args()
    global _PATH, _STORE, _MODEL, _CHART_TOOL
    _PATH = args.path
    _MODEL = args.model
    _CHART_TOOL = args.chart_tool

    spec = json.loads(Path(args.cases).read_text(encoding="utf-8"))
    by_id = {c["id"]: c for c in spec["cases"]}
    wanted = {i for i in args.only.split(",") if i}
    cases = [c for c in spec["cases"] if not wanted or c["id"] in wanted]

    _STORE = install_memory_store()
    today = periods.today_in(settings.report_timezone)
    all_orgs = sorted({o for c in cases for o in c["orgs"]})
    conn = get_connection()
    cur = conn.cursor()
    cur.execute("SELECT id, name, currency FROM organizations WHERE id = ANY(%s)", (all_orgs,))
    meta = {int(i): {"name": n, "currency": c or ""} for i, n, c in cur.fetchall()}
    conn.close()

    print(f"{len(cases)} cases · path {_PATH} · model {_MODEL or 'default'} · today {today}", flush=True)
    sessions: Dict[str, str] = {}
    report = []
    for n, case in enumerate(cases):
        if n and args.pause:
            time.sleep(args.pause)
        outcome = run_case(case, meta, sessions, by_id, today)
        report.append(outcome)
        c = outcome["checks"]
        fig = c["figures_ledger"] or c["figures_documents"]
        print(f"{case['id']} {case['kind']:12} {outcome['seconds']:>6}s llm={outcome['llm_calls']} "
              f"status={c['status']} ledger={(c['figures_ledger'] or {}).get('share')} "
              f"docs={(c['figures_documents'] or {}).get('share')}"
              f"{' carry=' + str(c['carry']['ok']) if c.get('carry') else ''}"
              f"{' ERR ' + c['error'] if c['error'] else ''}",
              flush=True)

    for t in threading.enumerate():  # let shadow comparisons finish writing
        if t is not threading.current_thread() and not t.daemon:
            t.join(40)

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    out = out_dir / f"replay_real_questions_{_PATH}{'_' + _MODEL if _MODEL else ''}_{stamp}.json"
    out.write_text(json.dumps({"today": str(today), "cases": report}, indent=1, default=str, ensure_ascii=False),
                   encoding="utf-8")
    out.with_suffix(".md").write_text(sheet(stamp, report), encoding="utf-8")
    cost = round(sum(r.get("cost_usd") or 0 for r in report), 3)
    print(f"\nReport: {out}\nSheet:  {out.with_suffix('.md')}\nEstimated cost ${cost}")
    return 0


def sheet(stamp: str, report: List[Dict[str, Any]]) -> str:
    times = sorted(r["seconds"] for r in report)
    p95 = times[min(len(times) - 1, int(0.95 * len(times)))] if times else None
    lines = [f"# Real-question replay — {stamp}", "", f"{len(report)} cases · p95 {p95}s", ""]
    lines += followup_summary(report)
    for r in report:
        c = r["checks"]
        lines += [f"## {r['id']} · {r['kind']} · {r['seconds']}s · {r['path'] or ''}/{r['layout'] or ''}",
                  f"**Q:** {r['question']}" + (f"  (follows {', '.join(r['context'])})" if r["context"] else ""),
                  f"Checks: {json.dumps({k: v for k, v in c.items() if v is not None}, default=str)}"]
        if r.get("note"):
            lines.append(f"Expected: {r['note']}")
        for label, refs in (("Ledger", r["references"]), ("Documents", r["alternatives"])):
            for ref in refs:
                if ref.get("error"):
                    lines.append(f"{label} reference error: {ref['error']}")
                    continue
                shown = [{k: v for k, v in row.items() if k not in ("organization_id", "currency")} for row in ref["rows"][:12]]
                lines.append(f"{label} `{ref['spec']['view']}` {ref['spec']['measures']}: {json.dumps(shown, ensure_ascii=False)}")
        lines += ["", "**Answer:**", "", (r["answer"] or "(empty)").strip()]
        for call in r.get("tool_calls") or []:
            lines.append(f"Tool: {call.get('name')} ok={call.get('ok')} rows={call.get('rows')} {call.get('ms')}ms "
                         f"{json.dumps(call.get('input'), ensure_ascii=False)}" + (f" ERROR {call['error']}" if call.get("error") else ""))
        if r.get("tables"):
            lines += ["", "Table: " + json.dumps(r["tables"][:15], default=str, ensure_ascii=False)]
        lines += ["", "---", ""]
    return "\n".join(lines)


def followup_summary(report: List[Dict[str, Any]]) -> List[str]:
    """Pass counts of the follow-up checks (carry, asks, file) per category; [] for sets without them."""
    counts: Dict[str, Dict[str, List[int]]] = {}
    for r in report:
        for check in ("carry", "asks", "file", "chart"):
            value = r["checks"].get(check)
            if value is None:
                continue
            ok = value if isinstance(value, bool) else bool(value.get("ok"))
            tally = counts.setdefault(r.get("category") or "-", {}).setdefault(check, [0, 0])
            tally[0] += ok
            tally[1] += 1
    if not counts:
        return []
    lines = ["Follow-up checks (screens, not the grade):", ""]
    totals: Dict[str, List[int]] = {}
    for category in sorted(counts):
        parts = []
        for check, (ok, n) in sorted(counts[category].items()):
            parts.append(f"{check} {ok}/{n}")
            totals.setdefault(check, [0, 0])
            totals[check][0] += ok
            totals[check][1] += n
        lines.append(f"- {category}: " + ", ".join(parts))
    lines += ["- **all**: " + ", ".join(f"{c} {ok}/{n}" for c, (ok, n) in sorted(totals.items())), ""]
    return lines


if __name__ == "__main__":
    sys.exit(main())
