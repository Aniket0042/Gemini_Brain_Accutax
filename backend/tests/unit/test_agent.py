"""Phase 2 agent: tool scoping and the bounded loop, with Bedrock and Cube faked."""
import time

import pytest

from gemini_brain.agent import loop, tools
from gemini_brain.semantic.catalog import ToolInputError
from gemini_brain.semantic.cube_client import CubeError

ORGS = [24, 25]
_REAL_LAW_ANSWER = loop.law.answer
META = {24: {"name": "Org One", "currency": "AED"}, 25: {"name": "Org Two", "currency": "AED"}}


@pytest.fixture(autouse=True)
def _no_presidio(monkeypatch):
    monkeypatch.setattr(loop, "redact_pii", lambda text: (text, {}))
    monkeypatch.setattr(loop.law, "answer", lambda question, messages, brief=False: None)
    monkeypatch.setattr(loop, "_no_cache", set())


def _ctx(deadline=60.0):
    return tools.ToolContext(organization_ids=list(ORGS), subject="test", deadline=time.monotonic() + deadline)


# ── Tool scope and errors ────────────────────────────────────────────────────

def test_scope_narrows_but_never_widens():
    ctx = _ctx()
    assert ctx.scope(None) == ORGS
    assert ctx.scope([25]) == [25]
    with pytest.raises(ToolInputError, match="not selected"):
        ctx.scope([25, 99])


def test_query_metrics_runs_on_the_narrowed_scope_without_the_scope_field(monkeypatch):
    seen = {}

    def fake_run(params, *, organization_ids, subject, deadline):
        seen.update(params=params, orgs=organization_ids)
        return {"rows": [], "row_count": 0}

    monkeypatch.setattr(tools.query_metrics, "run", fake_run)
    result, ok = tools.execute("query_metrics", {"view": "pnl", "measures": ["pnl.revenue"], "organization_ids": [24]}, _ctx())
    assert ok and seen == {"params": {"view": "pnl", "measures": ["pnl.revenue"]}, "orgs": [24]}


def test_a_scope_outside_the_chat_is_an_error_for_the_model(monkeypatch):
    monkeypatch.setattr(tools.query_metrics, "run", lambda *a, **k: pytest.fail("must not run"))
    result, ok = tools.execute("query_metrics", {"view": "pnl", "organization_ids": [7]}, _ctx())
    assert not ok and "not selected" in result["error"]


@pytest.mark.parametrize("error,expected", [
    (ToolInputError("Unknown measure 'pnl.ebitda'"), "Unknown measure"),
    (CubeError("down"), tools.FIGURES_UNAVAILABLE),
    (RuntimeError("boom"), "could not be answered"),
])
def test_tool_failures_become_errors_never_exceptions(monkeypatch, error, expected):
    def boom(*a, **k):
        raise error
    monkeypatch.setattr(tools.list_documents, "run", boom)
    result, ok = tools.execute("list_documents", {"type": "bills"}, _ctx())
    assert not ok and expected in result["error"]


def test_unknown_tool():
    result, ok = tools.execute("run_sql", {"sql": "select 1"}, _ctx())
    assert not ok and "Unknown tool" in result["error"]


def test_specs_without_cube_keep_law_and_guide(monkeypatch):
    def no_cube(*a, **k):
        raise CubeError("down")
    monkeypatch.setattr(tools, "get_catalog", no_cube)
    names = [s["toolSpec"]["name"] for s in tools.specs(_ctx())]
    assert names == ["search_vat_kb", "app_guide", "vat_penalty", "list_inbox_documents", "read_inbox_document"]


# ── The loop ─────────────────────────────────────────────────────────────────

class FakeAdapter:
    """Plays back scripted Bedrock responses, in order across adapters, and records what each was sent."""
    script = []
    step = 0
    log = []

    def __init__(self, model_id, label=""):
        self.model_id, self.sent, self.calls = model_id, [], 0

    def converse_with_tools(self, system, messages, tools_, max_tokens=0, purpose=""):
        self.sent.append([dict(m) for m in messages])
        FakeAdapter.log.append({"model": self.model_id, "system": system, "tools": tools_,
                                "last": (messages[-1].get("content") or [{}])[-1].get("text") if messages else None})
        step = FakeAdapter.script[min(FakeAdapter.step, len(FakeAdapter.script) - 1)]
        FakeAdapter.step += 1
        self.calls += 1
        return step

    def get_token_usage(self):
        return {"llm_calls": self.calls, "cost_usd": 0.0}


def tool_use(name, params, uid="t1"):
    return {"stopReason": "tool_use", "output": {"message": {"role": "assistant", "content": [
        {"toolUse": {"toolUseId": uid, "name": name, "input": params}}]}}}


def final(text):
    return {"stopReason": "end_turn", "output": {"message": {"role": "assistant", "content": [{"text": text}]}}}


@pytest.fixture
def agent(monkeypatch):
    FakeAdapter.step, FakeAdapter.log = 0, []
    monkeypatch.setattr(loop, "BedrockAdapter", FakeAdapter)
    monkeypatch.setattr(loop.tools, "specs", lambda ctx: [{"toolSpec": {"name": "query_metrics"}}])
    calls = []

    def fake_execute(name, params, ctx):
        calls.append((name, params))
        return {"rows": [{"organization_id": 24, "revenue": "5809352.00"}], "row_count": 1}, True

    monkeypatch.setattr(loop.tools, "execute", fake_execute)
    return calls


def test_one_tool_call_then_a_grounded_answer(agent):
    FakeAdapter.script = [tool_use("query_metrics", {"view": "pnl", "measures": ["pnl.revenue"]}),
                          final("Org One earned AED 5,809,352 in revenue this year.")]
    result = loop.run_agent("Revenue this year?", ORGS, META)
    assert result.status == "ok"
    assert result.answer.startswith("Org One earned")
    assert [c["name"] for c in result.tool_calls] == ["query_metrics"] and result.tool_calls[0]["rows"] == 1
    assert result.verification["grounded"] is True


def test_a_negative_figure_written_with_a_minus_is_grounded(monkeypatch, agent):
    monkeypatch.setattr(loop.tools, "execute", lambda name, params, ctx: (
        {"rows": [{"organization_id": 27, "revenue": "-832224.00"}], "row_count": 1}, True))
    FakeAdapter.script = [tool_use("query_metrics", {}), final("Org Four's revenue was AED -832,224.")]
    assert loop.run_agent("Revenue?", ORGS, META).verification["grounded"] is True


def test_a_cut_off_answer_is_asked_once_to_be_shorter(agent):
    cut = {"stopReason": "max_tokens", "output": {"message": {"role": "assistant", "content": []}}}
    FakeAdapter.script = [tool_use("query_metrics", {}), cut, final("Short summary: AED 5,809,352.")]
    result = loop.run_agent("Monthly trend since 2025", ORGS, META)
    assert result.answer == "Short summary: AED 5,809,352." and result.usage["llm_calls"] == 3


def test_tool_calls_in_a_cut_off_reply_still_run(agent):
    """Ten calls at once can end in max_tokens; their toolUse blocks still need results, or Bedrock refuses the
    next call ("tool_use ids were found without tool_result blocks")."""
    many = {"stopReason": "max_tokens", "output": {"message": {"role": "assistant", "content": [
        {"toolUse": {"toolUseId": f"u{i}", "name": "query_metrics", "input": {"organization_ids": [24]}}}
        for i in range(3)]}}}
    FakeAdapter.script = [many, final("Org One earned AED 5,809,352.")]
    result = loop.run_agent("Top customers for every organization", ORGS, META)
    assert result.status == "ok" and len(agent) == 3
    assert result.answer == "Org One earned AED 5,809,352."


def test_the_tool_budget_grows_with_the_organizations(agent, monkeypatch):
    monkeypatch.setattr(loop.settings, "agent_max_tool_calls", 6)
    ten = list(range(24, 34))
    FakeAdapter.script = [tool_use("query_metrics", {}, uid=f"t{i}") for i in range(20)] + [final("done")]
    loop.run_agent("Top 5 customers for each organization", ten, {o: {"name": f"Org {o}"} for o in ten})
    assert len(agent) == 12  # 10 organizations + 2, capped at MAX_TOOL_CALLS_MULTI_ORG


def test_one_organization_keeps_the_configured_budget(agent, monkeypatch):
    monkeypatch.setattr(loop.settings, "agent_max_tool_calls", 6)
    FakeAdapter.script = [tool_use("query_metrics", {}, uid=f"t{i}") for i in range(20)] + [final("done")]
    loop.run_agent("Loop", [24], {24: {"name": "Org 24"}})
    assert len(agent) == 6


def test_a_chart_follow_up_that_fetched_nothing_is_asked_once_to_fetch(agent):
    # "show me the graphs for the same": the figures are in history, but the chart is built only from this
    # turn's tool results, so an answer without a data call is sent back once.
    FakeAdapter.script = [final("The chart is attached below."), tool_use("query_metrics", {}),
                          final("Chart attached below: AED 5,809,352.")]
    result = loop.run_agent("show me the graphs for the same", ORGS, META, attachment="chart")
    assert [c["name"] for c in result.tool_calls] == ["query_metrics"] and result.data
    assert result.answer == "Chart attached below: AED 5,809,352."
    assert "fetched none" in (FakeAdapter.log[1]["last"] or "")


def test_the_fetch_nudge_is_sent_once_and_never_without_an_attachment(agent):
    FakeAdapter.script = [final("No figures needed.")]
    assert loop.run_agent("thanks", ORGS, META).usage["llm_calls"] == 1
    FakeAdapter.step = 0
    FakeAdapter.script = [final("Still nothing."), final("Still nothing.")]
    result = loop.run_agent("chart it", ORGS, META, attachment="chart")
    assert result.answer == "Still nothing." and result.usage["llm_calls"] == 2


def test_an_invented_figure_is_reported(agent):
    FakeAdapter.script = [tool_use("query_metrics", {}), final("Revenue was AED 7,777,777.")]
    result = loop.run_agent("Revenue?", ORGS, META)
    assert result.verification["grounded"] is False


def test_the_tool_budget_is_enforced(agent):
    FakeAdapter.script = [tool_use("query_metrics", {}, uid=f"t{i}") for i in range(10)] + [final("done")]
    result = loop.run_agent("Loop forever", ORGS, META, max_tool_calls=2)
    assert len(agent) == 2
    assert any(c.get("error") == loop.BUDGET_USED for c in result.tool_calls)


def test_the_model_is_told_to_answer_when_the_budget_runs_out(agent):
    FakeAdapter.script = [tool_use("query_metrics", {}), final("done")]
    adapters = []
    original = loop.BedrockAdapter

    def capture(*args, **kwargs):
        adapters.append(original(*args, **kwargs))
        return adapters[-1]

    loop.BedrockAdapter = capture
    try:
        loop.run_agent("One call only", ORGS, META, max_tool_calls=1)
    finally:
        loop.BedrockAdapter = original
    last_user = adapters[0].sent[-1][-1]
    assert {"text": loop.WRAP_UP} in last_user["content"]


def test_out_of_time_says_so(agent):
    FakeAdapter.script = [tool_use("query_metrics", {})]
    result = loop.run_agent("Slow", ORGS, META, deadline_seconds=loop.MIN_SECONDS_FOR_MODEL_CALL - 1)
    assert result.status == "deadline" and result.answer == loop.OUT_OF_TIME


def test_model_errors_never_raise(monkeypatch):
    class Broken(FakeAdapter):
        def converse_with_tools(self, *a, **k):
            raise RuntimeError("bedrock down")
    FakeAdapter.step, FakeAdapter.log = 0, []
    monkeypatch.setattr(loop, "BedrockAdapter", Broken)
    monkeypatch.setattr(loop.tools, "specs", lambda ctx: [])
    result = loop.run_agent("Anything", ORGS, META)
    assert result.status == "error" and result.answer == ""


def test_history_alternates_and_starts_with_the_user():
    history = [{"role": "assistant", "content": "hello"},
               {"role": "user", "content": "Compare revenue this year"},
               {"role": "assistant", "content": "Org One leads."},
               {"role": "user", "content": "and"}, {"role": "user", "content": "last quarter?"}]
    messages = loop._messages(history, "now only the top 2")
    assert [m["role"] for m in messages] == ["user", "assistant", "user", "assistant", "user"]
    assert messages[2]["content"][0]["text"] == "and\n\nlast quarter?"
    assert messages[-1]["content"][0]["text"] == "now only the top 2"


# ── Law route, answer model, parallel calls, caching ─────────────────────────

def test_law_questions_take_the_knowledge_base_answer(monkeypatch, agent):
    monkeypatch.setattr(loop.law, "answer", lambda question, messages, brief=False: loop.law.LawAnswer(
        answer="Correct it in the next return [1].", usage={"llm_calls": 1, "cost_usd": 0.01}))
    FakeAdapter.script = [final("must not be called")]
    result = loop.run_agent("Voluntary disclosure or next return for AED 8,000?", ORGS, META)
    assert result.route == "law" and result.answer.startswith("Correct it") and FakeAdapter.log == []


def test_the_answer_model_writes_after_the_tools(agent):
    FakeAdapter.script = [tool_use("query_metrics", {}), final("Revenue AED 5,809,352.")]
    loop.run_agent("Revenue?", ORGS, META, model_id="planner", answer_model_id="writer")
    assert [c["model"] for c in FakeAdapter.log] == ["planner", "writer"]


def test_one_turns_tool_calls_all_run_and_the_budget_cuts_the_rest(agent):
    two = {"stopReason": "tool_use", "output": {"message": {"role": "assistant", "content": [
        {"toolUse": {"toolUseId": "a", "name": "query_metrics", "input": {"period": "2026"}}},
        {"toolUse": {"toolUseId": "b", "name": "query_metrics", "input": {"period": "2025"}}},
        {"toolUse": {"toolUseId": "c", "name": "query_metrics", "input": {"period": "2024"}}}]}}}
    FakeAdapter.script = [two, final("Growth: AED 5,809,352.")]
    result = loop.run_agent("Growth over three years", ORGS, META, max_tool_calls=2)
    assert len(agent) == 2
    assert [c["ok"] for c in result.tool_calls] == [True, True, False]
    assert result.tool_calls[2]["error"] == loop.BUDGET_USED


def test_system_prompt_and_tools_are_marked_for_caching(agent):
    FakeAdapter.script = [final("No figures needed.")]
    loop.run_agent("Hello", ORGS, META)
    assert FakeAdapter.log[0]["system"][-1] == loop._CACHE_POINT
    assert FakeAdapter.log[0]["tools"][-1] == loop._CACHE_POINT


def test_a_refused_cache_point_is_dropped_for_good(monkeypatch, agent):
    class NoCache(FakeAdapter):
        def converse_with_tools(self, system, messages, tools_, max_tokens=0, purpose=""):
            if loop._CACHE_POINT in system:
                raise RuntimeError("ValidationException: cachePoint is not supported for this model")
            return super().converse_with_tools(system, messages, tools_, max_tokens, purpose)
    monkeypatch.setattr(loop, "BedrockAdapter", NoCache)
    FakeAdapter.script = [final("Plain answer.")]
    result = loop.run_agent("Hello", ORGS, META)
    assert result.answer == "Plain answer."
    refused = FakeAdapter.log[0]["model"]
    assert not loop._caching(refused) and loop._caching("in.anthropic.claude-haiku-4-5-20251001-v1:0")


@pytest.mark.parametrize("question", [
    "We found an error in last quarter's return that understated tax by AED 8,000. Voluntary disclosure, or correct it in the next return?",
    "A company leaves our VAT tax group mid-year. What output tax and input tax adjustments are needed?",
    "What is VAT?",
    "When does e-invoicing become mandatory for a business with AED 60 million revenue?",
    "Can we recover input VAT on employee entertainment expenses?",
    "Under UAE law, when is a VAT return due?",
    "Do we need to register for VAT if our turnover is AED 400,000?",
])
def test_law_questions_are_not_mistaken_for_organization_questions(question):
    assert not loop.law.about_the_organizations(question)


@pytest.mark.parametrize("question", [
    "What is VAT for each organization?", "Compare VAT payable for Q2 2026", "Compare tax payable",
    "Input VAT vs output VAT per entity this year", "Which entities have VAT return due this month?",
    # A QBR's VAT question once took the law route and the model worked out a due date from the dates asked.
    "For the last 3 months (12 Aug to 12 Nov 2026), what is our VAT position and when is the next return due?",
    "When is our next VAT return due?", "How much VAT do we owe this quarter?", "What is my output VAT for October?",
])
def test_organization_questions_never_take_the_law_route(question):
    assert loop.law.about_the_organizations(question)
    assert _REAL_LAW_ANSWER(question, []) is None


def test_progress_is_told_about_each_tool_before_it_runs(agent):
    FakeAdapter.script = [tool_use("query_metrics", {"view": "pnl"}), final("AED 5,809,352.")]
    seen = []
    loop.run_agent("Revenue?", ORGS, META, progress=lambda name, params: seen.append((name, params, len(agent))))
    assert seen == [("query_metrics", {"view": "pnl"}, 0)]


def test_the_law_route_passes_its_sources_block_on(monkeypatch, agent):
    block = {"type": "fta_sources", "sources": [{"n": 1}]}
    monkeypatch.setattr(loop.law, "answer", lambda q, m, brief=False: loop.law.LawAnswer(answer="Rule [1].", blocks=[block]))
    result = loop.run_agent("what is a deemed supply", [24], {})
    assert result.route == "law" and result.blocks == [block]


def test_app_guide_and_figure_results_are_kept_for_links_and_files(agent):
    FakeAdapter.script = [tool_use("app_guide", {"question": "how do I create an invoice"}, "g1"),
                          tool_use("query_metrics", {"view": "pnl", "measures": ["pnl.revenue"]}, "q1"),
                          final("Go to Sales > Create invoice.")]
    result = loop.run_agent("How do I create an invoice?", ORGS, META)
    assert [d["tool"] for d in result.data] == ["app_guide", "query_metrics"]



def test_law_answers_are_checked_against_the_cited_passages(monkeypatch, agent):
    block = {"type": "fta_sources", "sources": [{"n": 1}], "evidence_numbers": ["5", "375000"]}
    monkeypatch.setattr(loop.law, "answer", lambda q, m, brief=False: loop.law.LawAnswer(
        answer="Register when supplies exceed AED 375,000 [1].", blocks=[block]))
    result = loop.run_agent("When must I register for VAT?", [24], {})
    assert result.verification.get("grounded") is True


def test_brief_mode_reaches_the_prompt_and_the_law_route(monkeypatch, agent):
    seen = {}
    monkeypatch.setattr(loop.law, "answer", lambda q, m, brief=False: seen.update(brief=brief) or None)
    FakeAdapter.script = [final("AED 5,809,352.")]
    loop.run_agent("Revenue this year?", ORGS, META, brief=True)
    assert seen["brief"] is True and "Brief mode" in FakeAdapter.log[0]["system"][0]["text"]



def test_context_size_is_the_largest_single_call():
    from gemini_brain.reasoning.bedrock_client import BedrockAdapter
    adapter = BedrockAdapter("in.anthropic.claude-sonnet-5")
    adapter._track_usage({"inputTokens": 300, "cacheReadInputTokens": 10000, "outputTokens": 100})
    adapter._track_usage({"inputTokens": 2500, "cacheReadInputTokens": 10000, "outputTokens": 400})
    usage = adapter.get_token_usage()
    assert usage["context_tokens"] == 12900 and usage["input_tokens"] == 2800

    class Fixed:
        def __init__(self, usage):
            self.usage = usage

        def get_token_usage(self):
            return self.usage
    total = loop._usage(Fixed({"context_tokens": 9000, "input_tokens": 10}), Fixed({"context_tokens": 13000, "input_tokens": 5}))
    assert total == {"context_tokens": 13000, "input_tokens": 15}


# --- a claim about the books needs a look at the books -------------------------------------------------------

@pytest.mark.parametrize("text,expected", [
    ("This bill is already recorded in our books.", True),
    ("It is not recorded under that number.", True),
    ("The bill was not found in the books.", True),
    ("The statement matches the books.", True),
    ("The bill isn't recorded.", True),
    ("I could not check the books just now.", False),
    ("The supplier is Acme and the total is AED 105.", False),
    ("The invoice records a total of AED 105.", False),
])
def test_what_counts_as_a_claim_about_the_books(text, expected):
    assert loop.claims_books_unchecked(text, []) is expected


def test_a_claim_is_fine_after_the_books_were_looked_at():
    assert not loop.claims_books_unchecked("It is already recorded.", [{"tool": "list_documents"}])
    assert not loop.claims_books_unchecked("It is already recorded.", [{"tool": "review_vat"}])
    assert loop.claims_books_unchecked("It is already recorded.", [{"tool": "query_metrics"}])


def test_an_unchecked_claim_about_an_attached_file_is_sent_back_once_to_check(agent):
    FakeAdapter.script = [final("This bill is already recorded in our books."), tool_use("query_metrics", {}),
                          final("Checked: it is already recorded in our books.")]
    result = loop.run_agent("Is this bill recorded?", ORGS, META, documents="<file>", document_ids=("a",))
    assert "did not check the books" in (FakeAdapter.log[1]["last"] or "")
    assert result.answer.endswith(loop.UNCHECKED_BOOKS)  # query_metrics is not a look at the bills


def test_a_checked_claim_is_left_alone(agent, monkeypatch):
    monkeypatch.setattr(loop.tools, "execute", lambda name, params, ctx: ({"rows": [], "row_count": 0, "type": "bills"}, True))
    monkeypatch.setattr(loop.tools, "DATA_TOOLS", {**loop.tools.DATA_TOOLS, "list_documents": object()})
    FakeAdapter.script = [tool_use("list_documents", {"type": "bills"}), final("It is not recorded in our books.")]
    result = loop.run_agent("Is this bill recorded?", ORGS, META, documents="<file>", document_ids=("a",))
    assert result.answer == "It is not recorded in our books." and result.usage["llm_calls"] == 2


def test_the_guard_never_runs_without_attached_files(agent):
    FakeAdapter.script = [final("Invoices are already recorded in the books by the system.")]
    result = loop.run_agent("How are invoices handled?", ORGS, META)
    assert result.usage["llm_calls"] == 1 and not result.answer.endswith(loop.UNCHECKED_BOOKS)


def test_when_it_is_still_unchecked_after_one_nudge_the_answer_says_it_is_unconfirmed(agent):
    FakeAdapter.script = [final("The statement matches the books."), final("The statement matches the books.")]
    result = loop.run_agent("Does it match?", ORGS, META, documents="<file>", document_ids=("a",))
    assert result.answer.endswith(loop.UNCHECKED_BOOKS) and result.usage["llm_calls"] == 2


# --- a card the answer mentions must have been made this turn -------------------------------------------------

@pytest.mark.parametrize("text,expected", [
    ("I've prepared it. A card is shown below — click its button to apply the change in Outlook.", True),
    ("Nothing changes until you click it.", True),
    ("Click **Apply** on the card.", True),
    ("Click Download ZIP to get the files.", True),
    ("The category was removed from 3 emails.", False),
    ("I cannot delete emails; do it in Outlook.", False),
])
def test_what_counts_as_a_claim_about_a_card(text, expected):
    assert loop.claims_card_unmade(text, []) is expected


def test_a_card_claim_is_fine_when_a_card_was_made():
    assert not loop.claims_card_unmade("A card is shown below.", [{"type": "mail_action"}])


def test_a_card_claim_without_a_card_is_sent_back_once(agent):
    FakeAdapter.script = [final("A card is shown below — click its button."), final("A card is shown below.")]
    result = loop.run_agent("Remove the category Bills from all mails", ORGS, META)
    assert "no tool made a card" in (FakeAdapter.log[1]["last"] or "")
    assert result.answer.endswith(loop.NO_CARD) and result.usage["llm_calls"] == 2


def test_a_card_from_an_earlier_answer_gets_no_warning(agent):
    FakeAdapter.script = [final("A card is shown below."), final("Click Apply on the card shown in the earlier answer.")]
    result = loop.run_agent("Did you prepare it?", ORGS, META)
    assert not result.answer.endswith(loop.NO_CARD)


# ── make_chart (agent/chart_tool.py) ──────────────────────────────────────────

def test_make_chart_is_offered_only_when_the_request_allows_it(monkeypatch):
    monkeypatch.setattr(tools, "get_catalog", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("no cube")))
    assert "make_chart" not in [s["toolSpec"]["name"] for s in tools.specs(_ctx())]
    on = _ctx()
    on.chart_tool = True
    assert "make_chart" in [s["toolSpec"]["name"] for s in tools.specs(on)]
    # a specialist with a fixed tool list still gets it: it is a control tool
    on.allowed_tools = frozenset({"query_metrics"})
    assert "make_chart" in [s["toolSpec"]["name"] for s in tools.specs(on)]


def test_make_chart_runs_only_when_offered():
    off = _ctx()
    assert tools.execute("make_chart", {}, off)[1] is False
    off.chart_tool = True
    result, ok = tools.execute("make_chart", {"chart_type": "bar"}, off)
    assert ok and "attached below" in result["note"]


def test_a_make_chart_call_is_recorded_and_asks_for_figures(monkeypatch, agent):
    def execute(name, params, ctx):
        if name == "make_chart":
            return {"ok": True, "note": "chart"}, True
        return {"rows": [{"organization_id": 24, "revenue": "5809352.00"}], "row_count": 1}, True

    monkeypatch.setattr(loop.tools, "execute", execute)
    # The model calls make_chart but fetches nothing: it is sent back once for figures.
    FakeAdapter.script = [tool_use("make_chart", {"chart_type": "pie"}), final("Chart attached below."),
                          tool_use("query_metrics", {}, uid="t2"), final("Chart attached below: AED 5,809,352.")]
    result = loop.run_agent("i want this graphical representation", ORGS, META, chart_tool=True)
    assert result.chart_request == {"chart_type": "pie", "title": None}
    assert result.data and "fetched none" in (FakeAdapter.log[2]["last"] or "")
    assert "call make_chart" in str(FakeAdapter.log[0]["system"])


def test_no_chart_request_without_the_tool(agent):
    FakeAdapter.script = [tool_use("query_metrics", {}), final("Revenue was AED 5,809,352.")]
    result = loop.run_agent("Revenue this year?", ORGS, META)
    assert result.chart_request is None and "Charts\n- No chart is attached yet" not in FakeAdapter.log[0]["system"]


def test_an_unknown_chart_type_is_dropped():
    from gemini_brain.agent import chart_tool
    calls = [{"name": "make_chart", "ok": True, "input": {"chart_type": "radar", "title": " Receivables "}}]
    assert chart_tool.request_from(calls) == {"chart_type": None, "title": "Receivables"}
    assert chart_tool.request_from([{"name": "make_chart", "ok": False, "input": {}}]) is None


def test_the_chart_request_joins_the_wording_delivery():
    from gemini_brain.agent.preview import with_chart_request
    from gemini_brain.artifacts.delivery import Delivery, detect_delivery
    none = detect_delivery("how are we doing")
    assert with_chart_request(none, None) is none
    assert with_chart_request(none, {"chart_type": "line", "title": None}) == Delivery(mode="chart", chart_hint="line")
    assert with_chart_request(None, {"chart_type": None, "title": None}).wants_chart
    excel = detect_delivery("i want excel sheet")
    both = with_chart_request(excel, {"chart_type": None, "title": None})
    assert both.mode == "both" and both.format == "xlsx"
    pie = detect_delivery("show a pie chart")
    assert with_chart_request(pie, {"chart_type": "bar", "title": None}).chart_hint == "pie"


def test_rules_first_keeps_the_same_text_and_moves_only_the_header(monkeypatch):
    import datetime as dt
    from gemini_brain.agent import prompt
    from gemini_brain.config.settings import settings
    meta = {7: {"name": "Falcon LLC", "currency": "AED"}}
    day = dt.date(2026, 12, 14)
    monkeypatch.setattr(settings, "agent_prompt_rules_first", False)
    before = prompt.system_prompt(meta, [7], day, "Asia/Dubai")
    monkeypatch.setattr(settings, "agent_prompt_rules_first", True)
    after = prompt.system_prompt(meta, [7], day, "Asia/Dubai")
    assert before != after
    assert after.index(prompt.RULES) < after.index("Falcon LLC")
    assert before.index("Falcon LLC") < before.index(prompt.RULES)
    assert sorted(before.split()) == sorted(after.split())
    other = prompt.system_prompt({8: {"name": "Other", "currency": "USD"}}, [8], day, "Asia/Dubai")
    common = len(__import__("os").path.commonprefix([after, other]))
    assert common > len(prompt.RULES)


def test_trim_cut_off_drops_half_placeholder_and_broken_row():
    from gemini_brain.agent.loop import trim_cut_off
    cut = "Intro line.\n\n| Org | Rev |\n|---|---|\n| Alpha | 1,000.00 |\n| [ORG_7"
    assert trim_cut_off(cut).endswith("| Alpha | 1,000.00 |")
    assert "[ORG" not in trim_cut_off(cut)
    assert trim_cut_off("Total is AED 5. See [ORG_") == "Total is AED 5. See"
    assert trim_cut_off("A full sentence.\nSecond sentence.") == "A full sentence.\nSecond sentence."
    assert trim_cut_off("") == ""
    assert trim_cut_off("rows:\n| a | 1 |\n| b | 2") == "rows:\n| a | 1 |"
