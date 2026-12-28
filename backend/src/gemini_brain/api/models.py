"""
models.py — Pydantic request and response schemas for the Gemini Brain REST API.
"""
from __future__ import annotations

from typing import Annotated, Any, Dict, List, Literal, Optional
from pydantic import BaseModel, Field, model_validator

class UIContext(BaseModel):
    """Contextual metadata injected by the frontend UI."""
    active_year: Optional[str] = Field(default=None, description="The year currently selected or viewed in the UI.")
    contact_name: Optional[str] = Field(default=None, description="The customer or vendor currently viewed.")
    bank_account: Optional[str] = Field(default=None, description="The bank account currently selected.")
    current_page: Optional[str] = Field(default=None, description="The UI page or dashboard the user is currently on (e.g. /invoices, /reports/pl).")


class QueryRequest(BaseModel):
    """Payload for submitting a financial query to Gemini Brain."""

    query: str = Field(
        ...,
        description="The natural language financial query (e.g. 'Show total revenue for 2026').",
        examples=["What is our total revenue this year?"],
    )
    organization_id: Optional[int] = Field(
        default=None,
        description=(
            "Organization / Tenant ID for a single-organization query. If neither this "
            "nor organization_ids is given, the caller's first allowed organization is used."
        ),
        examples=[27],
    )
    organization_ids: Optional[List[int]] = Field(
        default=None,
        description=(
            "Organizations to query together, e.g. for a comparison. Every one must be "
            "assigned to the caller, or the whole request is refused. When organization_id "
            "is also given, it must be one of these."
        ),
        examples=[None],
    )
    user_id: Optional[int] = Field(
        default=None,
        description=(
            "User ID making the request. Ignored for authenticated calls — the "
            "caller's own id is taken from the access token."
        ),
        examples=[None],
    )
    db_name: str = Field(
        default="",
        description=(
            "Database override. Only databases named in DB_NAME_ALLOWLIST are "
            "accepted; anything else falls back to the configured database."
        ),
        examples=[""],
    )
    use_api: bool = Field(
        default=True,
        description="Whether to attempt live REST API retrieval before DB fallback.",
    )
    channel: Literal["app", "mcp"] = Field(
        default="app",
        description=(
            "Who reads the answer. 'mcp': an outside AI host through the MCP connector; the response is cut to the "
            "answer, its tables and FTA sources, with names and ID numbers as placeholders unless every organization "
            "is in MCP_FULL_DETAIL_ORGS."
        ),
    )
    session_id: Optional[str] = Field(
        default=None,
        description="Optional chat session UUID for conversation memory and project knowledge context.",
        examples=[None],
    )
    selected_model_key: Optional[str] = Field(
        default=None,
        description="Optional model override for model arena comparison.",
        examples=[None],
    )
    model: Optional[str] = Field(
        default="auto",
        description="Model key from GET /api/v1/models, or 'auto' for the thread's last pick (else the default).",
        examples=["auto"],
    )
    effort: Optional[str] = Field(
        default="exhaustive",
        description=(
            "Effort tier: quick | standard | thorough | exhaustive, or 'auto'. "
            "Defaults to 'exhaustive' — the highest tier each model supports is "
            "used automatically; there is no user-facing effort picker."
        ),
        examples=["exhaustive"],
    )
    ui_context: Optional[UIContext] = Field(
        default=None,
        description="Optional metadata from the frontend describing the user's current view.",
    )
    brief: bool = Field(
        default=False,
        description="When true, narration stays to a few short bullets instead of a full write-up.",
    )
    agent: Optional[str] = Field(
        default=None,
        description=(
            "Key of the specialist agent to answer, from GET /api/v1/agents (vat, ap, cash, or accutax for the "
            "general agent). Omitted: the agent that answered the thread's last turn, else the general agent."
        ),
        examples=[None],
    )
    incognito: bool = Field(
        default=False,
        description=(
            "An incognito chat: the thread is kept only while the chat is open, never listed in the person's "
            "history, and deleted when they leave. Usage and admin audit records still apply."
        ),
    )
    want_title: bool = Field(
        default=False,
        description=(
            "Set by the app on the first question of a new chat. The stream then also sends one "
            "{\"type\": \"title\", \"title\": ...} event: a short topic name for the chat."
        ),
    )
    dismissed_findings: List[Annotated[str, Field(max_length=400)]] = Field(
        default_factory=list,
        max_length=1000,
        description=(
            "Keys of VAT review findings and duplicate groups the user marked as not a problem (the `key` of a "
            "vat_review card item). The review leaves them out of its counts and lists."
        ),
    )
    attachments: List[str] = Field(
        default_factory=list,
        max_length=10,
        description=(
            "Ids from POST /uploads of the files this question is about. They must be this user's, in this thread, "
            "and read (status ready). At most UPLOAD_MAX_FILES."
        ),
    )

    @model_validator(mode="after")
    def _org_fields_agree(self) -> "QueryRequest":
        from gemini_brain.config.settings import settings
        if settings.ai_auth_mode == "gateway" and self.db_name:
            raise ValueError("Database selection is not available through the authenticated gateway.")
        # An explicit empty selection is a client bug, not a request for the default org.
        if self.organization_ids is not None and not self.organization_ids:
            raise ValueError("organization_ids must name at least one organization.")
        if (
            self.organization_ids is not None
            and self.organization_id is not None
            and self.organization_id not in self.organization_ids
        ):
            raise ValueError("organization_id must be one of organization_ids when both are given.")
        return self

    def requested_org_ids(self) -> List[int]:
        """Every organization this request names; the single-org field is a one-item list."""
        if self.organization_ids is not None:
            return list(self.organization_ids)
        return [self.organization_id] if self.organization_id is not None else []


class TokenUsageSchema(BaseModel):
    input_tokens: int = Field(default=0)
    output_tokens: int = Field(default=0)
    #: Prompt tokens the model read from, or stored in, its cache. Not part of input_tokens.
    cache_read_tokens: int = Field(default=0)
    cache_write_tokens: int = Field(default=0)
    llm_calls: int = Field(default=0)
    cost_usd: float = Field(default=0.0)
    elapsed_seconds: float = Field(default=0.0)


class RoutingInfoSchema(BaseModel):
    type: int = Field(..., description="Intent classification type ID (1-7).")
    type_label: str = Field(..., description="Human readable intent type label.")
    path: str = Field(..., description="Execution path: gemini_direct, api_then_anthropic, or db_fallback.")
    reason: Optional[str] = Field(default=None)
    api_endpoint: Optional[str] = Field(default=None)
    complexity: Optional[str] = Field(default=None)
    bedrock_model: Optional[str] = Field(default=None)
    layout: Optional[str] = Field(
        default=None,
        description="Multi-organization answers only: metric | multi_metric | series | per_org | merged | overlap | collapsed | direct.",
    )


class NoticeSchema(BaseModel):
    kind: str
    code: str
    title: str
    message: str
    suggestions: List[str] = Field(default_factory=list)
    retryable: bool = False
    request_id: str = ""


class DataSourceSchema(BaseModel):
    tier: str = ""
    endpoint: Optional[str] = None
    row_count: int = 0
    truncated: bool = False
    as_of: Optional[str] = None


# ── Structured response blocks (UI rebuild, phase 1) ──────────────────────
# A response is a list of typed blocks instead of one narrated string, so the
# client can give a KPI figure and a data table their own chrome instead of
# both flattening into the same markdown container. Additive alongside
# `answer`/`table_markdown` — see docs/UI rebuild plan for the migration.
#
# Deliberately permissive (`Dict[str, Any]` with only `type` required) rather
# than a strict discriminated union: new block types (chart, image) land in
# later phases without a schema migration, and an old client that doesn't
# recognise a `type` still gets a well-formed dict it can ignore.
class ResponseBlock(BaseModel):
    type: str = Field(..., description="markdown | table | kpi_grid | code | chart | canvas | artifact | image | action_button")

    model_config = {"extra": "allow"}


class QueryResponse(BaseModel):
    """Complete response payload for a Gemini Brain query."""

    answer: str = Field(..., description="The generated natural language answer.")
    blocks: List[ResponseBlock] = Field(
        default_factory=list,
        description=(
            "Structured content blocks for the answer (markdown, table, kpi_grid, "
            "code, chart, canvas, artifact). Prefer this over answer/table_markdown "
            "when present; not every formatter is ported yet, so it always contains "
            "at least one markdown block as a fallback."
        ),
    )
    sql: Optional[str] = Field(default=None, description="SQL query executed (if DB fallback path).")
    sql_traces: List[Dict[str, Any]] = Field(default_factory=list, description="SQL queries executed during query evaluation.")
    api_traces: List[Dict[str, Any]] = Field(default_factory=list, description="Accutax REST API calls (endpoint, params, status) executed during query evaluation.")
    llm_traces: List[Dict[str, Any]] = Field(default_factory=list, description="Bedrock/Claude LLM calls (model, purpose, tokens, duration) executed during query evaluation.")
    context_window: Optional[Dict[str, Any]] = Field(default=None, description="Session's cumulative token usage against a fixed budget, independent of the selected model. {used, limit, remaining, percent}.")
    agent: Optional[Dict[str, Any]] = Field(default=None, description="The agent that answered: {key, name}.")
    agent_status: Optional[Dict[str, Any]] = Field(default=None, description="A specialist's one-line status after this run, for its card: {headline, badge, tone}.")
    usage: Optional[Dict[str, Any]] = Field(default=None, description="AI usage of the buckets this question charged: {mode: full|lite, banner, internal, owners: [{owner_user_id, plan_label, percent, state, resets_at, user}]}. None when limits are off.")
    results: List[Any] = Field(default_factory=list, description="Raw structured results list.")
    error: Optional[str] = Field(default=None, description="Error message if processing failed.")
    status: str = Field(default="ok", description="ok | empty | partial | degraded | failed")
    notice: Optional[NoticeSchema] = Field(default=None, description="Structured user-safe notice.")
    data_source: Optional[DataSourceSchema] = Field(default=None, description="Data provenance tier and endpoint.")
    table_markdown: Optional[str] = Field(default=None, description="Pre-rendered deterministic table.")
    request_id: str = Field(default="", description="Correlation request ID.")
    pii_redacted: bool = Field(default=False, description="Whether PII entities were detected and redacted from the query.")
    pii_redactions: Dict[str, int] = Field(default_factory=dict, description="Counts of redacted PII entity types.")
    token_usage: TokenUsageSchema = Field(..., description="Token and cost metrics.")
    agent_trace: List[Dict[str, Any]] = Field(default_factory=list, description="Step-by-step execution trace.")
    routing_info: Optional[RoutingInfoSchema] = Field(default=None, description="Routing classification metadata.")
    query_trace: Optional[Dict[str, Any]] = Field(default=None, description="Detailed per-stage latency trace metrics.")
    policy: Optional[PolicySchema] = Field(default=None, description="Model and effort tier used for this request.")
    verification: Optional[VerificationSchema] = Field(default=None, description="Numeric grounding check result.")
    comparison: Optional[Dict[str, Any]] = Field(
        default=None,
        description=(
            "Multi-organization answers on one metric only: the ranking computed in code "
            "(metric, label, unit, currency, rows with rank/value/share_pct, missing, total)."
        ),
    )
    organizations: List[Dict[str, Any]] = Field(
        default_factory=list,
        description=(
            "Multi-organization answers only: each organization queried, with its name, "
            "currency and status (ok | partial | empty | degraded | failed)."
        ),
    )


class PolicySchema(BaseModel):
    """Which model answered, at what effort, and what verification ran."""

    model: str = Field(default="")
    model_label: str = Field(default="")
    effort_requested: str = Field(default="auto")
    effort_delivered: str = Field(default="standard")
    auto: bool = Field(default=True)
    auto_reason: str = Field(default="")
    degraded_reason: str = Field(default="")
    verification: Dict[str, bool] = Field(default_factory=dict)
    budgets: Dict[str, int] = Field(default_factory=dict)


class VerificationSchema(BaseModel):
    """Result of checking every figure in the answer against retrieved data."""

    checked: int = Field(default=0)
    matched: int = Field(default=0)
    unmatched: List[str] = Field(default_factory=list)
    grounding_rate: float = Field(default=1.0)
    grounded: bool = Field(default=True)
    enforced: bool = Field(default=False)
    #: Claims the figures do not support even though each figure exists in the data (policy/claim_check.py).
    claim_issues: List[str] = Field(default_factory=list)


class ModelInfo(BaseModel):
    key: str
    label: str
    description: str
    provider: str = "bedrock"
    context_window: int = 0
    max_output: int = 0
    supports: List[str] = Field(default_factory=list)
    efforts: List[str] = Field(default_factory=list)
    cost_per_mtok: Dict[str, float] = Field(default_factory=dict)
    latency_class: str = "fast"
    #: Shown beside the picker when this model is picked ("Slow: answers can take 1-2 minutes."). Empty = nothing.
    latency_note: str = ""
    deprecated: bool = False
    #: Shown in the picker's top-level list rather than under "More models".
    primary: bool = False
    #: Credential or capability the deployment must have for this model.
    requires: str = ""
    available: bool = True


class EffortInfo(BaseModel):
    name: str
    label: str
    description: str
    target_latency: str = ""
    adds: List[str] = Field(default_factory=list)
    max_retrievals: int = 0


class ModelCatalogResponse(BaseModel):
    """Everything the client needs to render the model and effort pickers."""

    models: List[ModelInfo] = Field(default_factory=list)
    efforts: List[EffortInfo] = Field(default_factory=list)
    default_model: str = "auto"
    default_effort: str = "auto"
    #: True when one model answers every chat (always, now): the client hides the picker.
    picker_hidden: bool = False
    #: Whether this user can have an invoice drafted by chat. False: the client does not offer it.
    can_draft_invoices: bool = False


class HealthResponse(BaseModel):
    status: str = Field(default="ok")
    version: str = Field(default="0.1.0")
    service: str = Field(default="gemini-brain-api")


class ModelDiagnosticRequest(BaseModel):
    test_prompt: str = Field(
        default="Respond with 'OK'",
        description="Prompt to send to AI models for diagnostic test.",
        examples=["Respond with 'OK'"],
    )


class ModelStatusSchema(BaseModel):
    name: str = Field(...)
    model_id: str = Field(...)
    provider: str = Field(...)
    status: str = Field(..., description="Status: ok or error")
    latency_ms: int = Field(...)
    sample_response: Optional[str] = Field(default=None)
    error: Optional[str] = Field(default=None)


class ServiceStatusSchema(BaseModel):
    service: str = Field(...)
    target: str = Field(...)
    status: str = Field(...)
    latency_ms: int = Field(...)
    http_code: Optional[int] = Field(default=None)
    error: Optional[str] = Field(default=None)


class ModelHealthResponse(BaseModel):
    overall_status: str = Field(..., description="Overall status: ok or degraded")
    summary: Dict[str, int] = Field(...)
    models: List[ModelStatusSchema] = Field(...)
    services: List[ServiceStatusSchema] = Field(...)


class LoginRequest(BaseModel):
    """Payload for login when calling JSON auth endpoint."""

    username: str = Field(..., description="Email address / username", examples=["user_single@example.com"])
    password: str = Field(..., description="Password", examples=["TestPass123!"])


class HandoffRequest(BaseModel):
    """One-time code issued by the dashboard for continuing a chat here."""

    code: str = Field(..., min_length=20, max_length=128, pattern=r"^[A-Za-z0-9_-]+$", description="One-time handoff code.")


class HandoffContext(BaseModel):
    """Dashboard context carried with a handoff."""

    organization_id: Optional[int] = None
    session_id: Optional[str] = None
    current_page: Optional[str] = None
    name: Optional[str] = None
    conversation: List[Dict[str, Any]] = Field(default_factory=list)


class TokenResponse(BaseModel):
    """OAuth2 JWT access token response for Swagger and API clients."""

    access_token: str = Field(..., description="JWT bearer token.")
    token_type: str = Field(default="bearer", description="Token type.")
    expires_in: int = Field(default=3600, description="Token validity duration in seconds.")
    user_id: int = Field(..., description="Authenticated user ID.")
    email: str = Field(..., description="Authenticated user email.")
    allowed_org_ids: List[int] = Field(default_factory=list, description="Allowed tenant organization IDs.")
    tenants: List[Dict[str, Any]] = Field(default_factory=list, description="Metadata list of accessible tenant organizations.")
    handoff: Optional[HandoffContext] = Field(default=None, description="Dashboard context, present only on /auth/handoff.")


class TenantInfo(BaseModel):
    """Metadata describing a single selectable tenant organization in the UI."""

    id: int = Field(..., description="Organization ID.")
    name: str = Field(..., description="Full canonical organization name.")
    display_name: str = Field(..., description="User-friendly display name.")
    tag: str = Field(default="", description="Specialty / capability tag.")
    badge_color: str = Field(default="emerald", description="UI badge accent color.")
    industry: str = Field(default="", description="Company industry.")
    currency: str = Field(default="AED", description="Operating currency.")
    description: str = Field(default="", description="Summary of key data & strengths in database.")


class TenantListResponse(BaseModel):
    """Response returned when fetching accessible tenant organizations."""

    status: str = Field(default="success", description="Status code.")
    user_id: int = Field(..., description="Authenticated user ID.")
    email: str = Field(..., description="Authenticated user email.")
    tenants: List[TenantInfo] = Field(default_factory=list, description="List of accessible tenants.")
    multi_org_enabled: bool = Field(
        default=False,
        description="Whether one query may name several organizations. The UI shows multi-select only when true.",
    )
    max_orgs_per_query: int = Field(default=1, description="Most organizations one query may name.")


class CreateSessionRequest(BaseModel):
    organization_id: Optional[int] = Field(default=None, description="Tenant this thread belongs to.")
    organization_ids: Optional[List[int]] = Field(
        default=None,
        description="Organizations a multi-organization thread belongs to. Fixed for the life of the thread.",
    )
    session_id: Optional[str] = Field(default=None, description="Optional client-generated UUID.")

    def requested_org_ids(self) -> List[int]:
        if self.organization_ids:
            return list(self.organization_ids)
        return [self.organization_id] if self.organization_id is not None else []


class ChatSessionSchema(BaseModel):
    id: str
    user_id: int
    organization_id: Optional[int] = None
    organization_ids: List[int] = Field(
        default_factory=list,
        description="The thread's organization scope, sorted. Empty until its first scoped request.",
    )
    name: str = "New Chat"
    created_at: Optional[str] = None
    updated_at: Optional[str] = None
    message_count: int = 0
    cursor: Optional[str] = Field(default=None, description="Pass as `before` to list the threads after this one.")
    first_question: Optional[str] = Field(
        default=None, description="Start of the first question, while the thread has no title of its own."
    )


class ChatSessionListResponse(BaseModel):
    sessions: List[ChatSessionSchema] = Field(default_factory=list)
    has_more: bool = Field(default=False, description="Older threads exist: ask again with before=next_cursor.")
    next_cursor: Optional[str] = None


class RenameSessionRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=255, description="The thread's new title.")
    only_if_default: bool = Field(
        default=False,
        description="Set the title only while the thread still has the default name (for automatic titles).",
    )


class ChatMessageSchema(BaseModel):
    role: str
    content: str
    created_at: Optional[str] = None
    blocks: Optional[List[Dict[str, Any]]] = None
    id: Optional[int] = Field(default=None, description="Pass as `before_id` to load the messages before this one.")


class ChatMessageListResponse(BaseModel):
    session_id: str
    messages: List[ChatMessageSchema] = Field(default_factory=list)
    has_more: bool = Field(default=False, description="Older messages exist: ask again with before_id.")
    #: The thread's context-window meter, so a reopened thread shows its usage before the next answer.
    context_window: Optional[Dict[str, Any]] = None
    #: Tokens every answer in this chat used so far (input, output, cache read and write); None when usage is unavailable.
    token_usage: Optional[Dict[str, int]] = None


class UploadInfo(BaseModel):
    """One attached file, as the chat shows it."""
    id: str
    name: str
    size: int = Field(description="Bytes.")
    kind: str = Field(description="pdf, png, jpeg, webp, docx, xlsx or csv.")
    pages: int
    status: str = Field(description="uploaded, reading, ready or failed.")
    failure_reason: str = Field(default="", description="Why reading failed, or a note when it only partly worked.")
    summary: str = Field(default="", description="One line about what the file is, once read.")
    document_type: str = Field(default="", description="tax_invoice, simplified_tax_invoice, receipt, statement, contract or other; empty until read.")
    checks_failed: int = Field(default=0, description="How many code checks on the read failed (totals, VAT, TRN).")
    problems: List[str] = Field(default_factory=list, description="Each failed check as one plain sentence.")
    attached: bool = Field(default=False, description="True once a question was sent with this file.")


class UploadConfig(BaseModel):
    """What the composer needs to show or hide the paperclip and check files before sending."""
    enabled: bool
    max_bytes: int = 0
    max_pages: int = 0
    max_files: int = 0
    daily_pages: int = 0
    pages_used_today: int = 0
    accept: List[str] = Field(default_factory=list, description="File extensions the picker offers.")



class AgentInfo(BaseModel):
    """One specialist agent, for the Agents panel."""

    key: str
    name: str
    role: str
    icon: str = "sparkles"
    tools: List[str] = Field(default_factory=list)
    run_prompt: str = ""
    run_label: str = ""
    suggestions: List[str] = Field(default_factory=list)
    #: Routines the agent will run on its own once scheduling is built; shown as "coming soon".
    routines: List[str] = Field(default_factory=list)
    #: The steps of the live run card: {tool, label, expected}.
    plan: List[Dict[str, Any]] = Field(default_factory=list)
    default: bool = False


class AgentListResponse(BaseModel):
    agents: List[AgentInfo] = Field(default_factory=list)
    default_agent: str = "accutax"


# ── Bot Schemas (docs/VAT_BOT_IMPLEMENTATION_PLAN.md) ─────────────────────────

from gemini_brain.bots.schema import BotDraft, BotIssue


class TemplateItem(BaseModel):
    id: str
    title: str
    summary: str
    draft: BotDraft
    #: Monthly cost estimate in credits, as on the setup card.
    monthly_credits: Optional[int] = None


class BotTemplatesResponse(BaseModel):
    templates: List[TemplateItem] = Field(default_factory=list)


class WatchItem(BaseModel):
    id: str
    label: str
    side: str
    default_on: bool


class BotWatchesResponse(BaseModel):
    watches: List[WatchItem] = Field(default_factory=list)


class NextRunInfo(BaseModel):
    at: str
    reason: str


class DraftResponse(BaseModel):
    draft: BotDraft
    issues: List[BotIssue] = Field(default_factory=list)
    next_runs: List[NextRunInfo] = Field(default_factory=list)
    monthly_credits: int = 0


class FromTemplateRequest(BaseModel):
    template_id: str
    org_ids: List[int] = Field(default_factory=list)
    agent: Optional[str] = None     # None: the agent that owns the template


class FromSentenceRequest(BaseModel):
    text: str
    org_ids: List[int] = Field(default_factory=list)
    agent: str = "vat"


class FromChatRequest(BaseModel):
    question: str
    agent: str = "vat"
    org_ids: List[int] = Field(default_factory=list)


class CheckDraftRequest(BaseModel):
    draft: BotDraft


class TryDraftRequest(BaseModel):
    draft: BotDraft
    preset: str = "last_month"


class CreateBotRequest(BaseModel):
    draft: BotDraft
    status: Literal["active", "paused"] = "active"


class UpdateBotRequest(BaseModel):
    name: Optional[str] = Field(None, min_length=1, max_length=60)
    draft: Optional[BotDraft] = None
    #: "error" is set by the runner only, never by the user.
    status: Optional[Literal["active", "paused"]] = None
    status_note: Optional[str] = Field(None, max_length=200)


class BotListResponse(BaseModel):
    bots: List[Dict[str, Any]]


class BotTickResult(BaseModel):
    bot_id: str
    name: str
    status: str
    summary: Optional[Dict[str, Any]] = None


class BotTickResponse(BaseModel):
    timestamp: str
    ran: int
    results: List[Dict[str, Any]] = Field(default_factory=list)


class BotFindingItem(BaseModel):
    bot_id: str
    bot_name: str
    key: str
    org_id: int
    rule: str
    watch_id: Optional[str] = None
    watch_label: Optional[str] = None
    why_text: Optional[str] = None
    state: str
    amount: Optional[float] = None
    first_seen_run: Optional[str] = None
    last_seen_run: Optional[str] = None
    updated_at: Optional[str] = None


class BotApprovalItem(BaseModel):
    id: str
    run_id: Optional[str] = None
    bot_id: str
    bot_name: Optional[str] = None
    action: str = "email_outside"
    status: str = "pending"  # "pending" | "approved" | "rejected"
    recipient: Optional[str] = None
    subject: Optional[str] = None
    content: Optional[str] = None
    created_at: Optional[str] = None
    decided_at: Optional[str] = None


class EditApprovalRequest(BaseModel):
    recipient: Optional[str] = None
    subject: Optional[str] = None
    content: Optional[str] = None


class BotMemoryItem(BaseModel):
    id: int
    bot_id: str
    text: str
    source: str  # "note" | "dismissal"
    finding_key: Optional[str] = None
    created_at: Optional[str] = None


class CreateMemoryRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=200)
    #: Users add notes; "dismissal" lines come only from dismissing a finding.
    source: Literal["note"] = "note"


class BotInboxResponse(BaseModel):
    """The Inbox page (bots/inbox.py): findings with their details, counts, per-bot counts and VAT at stake."""
    unread_count: int
    bots_count: int
    counts: Dict[str, int] = Field(default_factory=dict)
    bots: List[Dict[str, Any]] = Field(default_factory=list)
    at_stake: List[Dict[str, Any]] = Field(default_factory=list)
    at_stake_by_agent: Dict[str, List[Dict[str, Any]]] = Field(default_factory=dict)
    fixed_this_week: List[Dict[str, Any]] = Field(default_factory=list)
    runs: List[Dict[str, Any]] = Field(default_factory=list)
    findings: List[Dict[str, Any]] = Field(default_factory=list)
    approvals: List[BotApprovalItem] = Field(default_factory=list)


class DismissFindingRequest(BaseModel):
    note: Optional[str] = Field(None, max_length=200)
    supplier: Optional[str] = Field(None, max_length=200)


class BotEventRequest(BaseModel):
    event: str
    org_id: int
    document_id: Optional[int] = None
    document_ids: List[int] = Field(default_factory=list)


class BotEventResponse(BaseModel):
    status: str
    event: str
    org_id: int
    bots_checked: int = 0
    findings_matched: int = 0
    new_findings: int = 0
    quiet_hours: bool = False
    details: List[Dict[str, Any]] = Field(default_factory=list)
