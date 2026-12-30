"""
settings.py — Environment-driven configuration via Pydantic BaseSettings.

All environment variables the Gemini Brain subsystem reads are declared here.
Values are loaded from the process environment (and optionally from a .env file
via python-dotenv) at import time.

Original locations:
  - api_agent.py             (ACCUTAX_BASE_URL)
  - executor.py              (DB_HOST … DB_PASSWORD)
  - bedrock_client.py        (BEDROCK_REGION, BEDROCK_MODEL_ID, etc.)
"""
from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Annotated, Optional
from dotenv import load_dotenv
from pydantic_settings import BaseSettings, NoDecode
from pydantic import Field, field_validator

#: Repository root: settings.py → config → gemini_brain → src → <root>
_ENV_FILE = Path(__file__).resolve().parents[4] / ".env"

# pydantic-settings' own `env_file` support (below) only loads .env values into
# this module's `GeminiBrainSettings` fields — it never touches the real process
# environment. Anything read via a bare `os.getenv()` elsewhere (boto3's default
# AWS credential chain, the agents/ pipeline's module-level env lookups) sees
# nothing from .env without this. `override=False` so already-set real env vars
# (a deployment platform's injected config) always win over the local file.
load_dotenv(_ENV_FILE, override=False)


class GeminiBrainSettings(BaseSettings):
    """Centralised, validated configuration for the Gemini Brain package."""

    # ── AWS Bedrock ────────────────────────────────────────────
    bedrock_region: str = Field(default="ap-south-1")
    bedrock_model_id: str = Field(
        default="in.anthropic.claude-sonnet-5",
        description="Primary Bedrock model (Sonnet-class). India-region profile.",
    )
    bedrock_model_id_fast: str = Field(
        default="in.anthropic.claude-haiku-4-5-20251001-v1:0",
        description="Fast/cheap Bedrock model (Haiku-class). India-region profile.",
    )
    bedrock_max_tokens: int = Field(default=2000)
    bedrock_connect_timeout_seconds: float = Field(default=5.0, gt=0)
    bedrock_read_timeout_seconds: float = Field(
        default=45.0,
        gt=0,
        description="Longest wait for a Bedrock response (or the next stream chunk). boto3's default is 60 s.",
    )
    bedrock_max_attempts: int = Field(
        default=2,
        ge=1,
        description="Total attempts per Bedrock call at the SDK level (boto3's legacy default is 5).",
    )

    # ── Accutax Backend API ────────────────────────────────────
    accutax_base_url: str = Field(default="http://13.127.157.108:8081")
    accutax_api_timeout_seconds: float = Field(
        default=15.0,
        gt=0,
        description="Longest one Accutax REST call from the assistant may take (the write actions' client).",
    )

    # ── Write actions (invoices and quotes by chat) ────────────
    ai_write_actions_enabled: bool = Field(
        default=False,
        description=(
            "Lets the assistant prepare records in Accutax (draft invoices and quotes) that the person then confirms "
            "with a click. Off: no write tool is offered and every confirm is refused."
        ),
    )
    ai_write_tools: str = Field(
        default="",
        description="Comma-separated write tools to offer while AI_WRITE_ACTIONS_ENABLED is on. Empty = all of them except the ones that change the books (finalise_sales_invoice), which must be named here.",
    )
    ai_write_users: str = Field(
        default="",
        description="Comma-separated emails or user ids who may use write actions. Empty = everyone.",
    )
    pending_action_dir: str = Field(
        default="",
        description=(
            "Directory for drafts the assistant prepared and the person has not confirmed yet, one JSON file each. "
            "Empty = <system temp>/accutax-pending-actions."
        ),
    )
    pending_action_ttl_hours: int = Field(
        default=24,
        ge=1,
        description="Hours a prepared draft can still be confirmed; after that it expires and is swept.",
    )
    ai_auth_mode: str = Field(default="legacy", pattern="^(legacy|gateway)$")
    ai_gateway_config_file: str = Field(default="", description="Private server configuration for gateway-only authentication; never a frontend variable.")
    handoff_service_key: str | None = Field(
        default=None,
        description=(
            "Optional shared secret sent as X-Handoff-Service-Key when exchanging a "
            "dashboard handoff code (env HANDOFF_SERVICE_KEY). Omitted when unset."
        ),
    )
    accutax_app_url: str = Field(
        default="https://accutax-bk-testing.netlify.app",
        description=(
            "Public URL of the Accutax web app (the frontend users click "
            "into), NOT the REST API host above. Used to build deep links "
            "from App Guidance answers into the live app — see "
            "knowledge/guide_loader.py SECTION_ROUTES. Override via "
            "ACCUTAX_APP_URL for production."
        ),
    )

    # ── PostgreSQL Database ────────────────────────────────────
    db_host: str = Field(default="127.0.0.1")
    db_port: int = Field(default=5432)
    db_name: str = Field(default="accutax_llm")
    db_name_allowlist: Optional[str] = Field(
        default="",
        description=(
            "Comma-separated extra databases a request may select via the "
            "db_name field. The configured db_name is always allowed."
        ),
    )

    db_pool_enabled: bool = Field(
        default=True,
        description="Reuse database connections (db/connection.py). False opens one per query.",
    )
    db_pool_max: int = Field(
        default=10,
        ge=1,
        description="Pooled connections per database. When all are busy, a caller gets a direct connection.",
    )
    db_user: str = Field(default="accutax_llm_user")
    db_password: Optional[str] = Field(
        default=None,
        description="PostgreSQL password. Must be supplied via environment.",
    )

    # ── API Server & Security Settings ─────────────────────────
    api_host: str = Field(default="0.0.0.0", description="API server host.")
    api_port: int = Field(default=8000, description="API server port.")
    cors_origins: Annotated[list[str], NoDecode] = Field(
        default=[
            "http://localhost:3000",
            "http://localhost:5173",
            "http://localhost:5175",
            "http://127.0.0.1:3000",
            "http://127.0.0.1:5173",
            "http://127.0.0.1:5175",
            "https://accutaxai.netlify.app",
            "https://accutax-bk-testing.netlify.app",
        ],
        description="Allowed CORS origins for API requests.",
    )

    @field_validator("cors_origins", mode="before")
    @classmethod
    def _split_cors_origins(cls, value):
        if value is None or value == "":
            return []
        if isinstance(value, str):
            stripped = value.strip()
            if stripped.startswith("["):
                return value
            return [origin.strip() for origin in stripped.split(",") if origin.strip()]
        return value
    jwt_secret: str = Field(
        default="",
        description="Secret key for signing and verifying JWT tokens. Must be supplied via environment variable JWT_SECRET.",
    )
    accutax_jwt_secret: str = Field(
        default="",
        description=(
            "Accutax Nest JWT secret (JWT_SECRET_KEY). When set, Gemini Brain "
            "accepts the same bearer the main app already holds so the in-app "
            "chat widget can call /query without a second login."
        ),
    )
    handoff_service_key: str = Field(
        default="",
        description=(
            "The Accutax backend's HANDOFF_SERVICE_KEY, sent as x-handoff-service-key when this server redeems a "
            "one-time handoff code (POST /handoff/exchange). Empty: the code is sent alone, which works only while "
            "the Accutax backend has no key set."
        ),
    )
    bot_service_token: str = Field(
        default="",
        description="Shared secret for backend-to-backend bot triggers (POST /api/v1/bots/tick, POST /api/v1/bots/event).",
    )
    bot_scheduler_enabled: bool = Field(
        default=False,
        description=(
            "Run bots inside this service (bots/scheduler.py): due bots on their schedule, and a poll for new bills "
            "and sales invoices for monitor bots. Turn on in one environment's service only."
        ),
    )
    mail_inbox_tools_enabled: bool = Field(
        default=True,
        description=(
            "Read the Accutax inbox (mail_inbox/): the agent tools list_inbox_documents and read_inbox_document, "
            "and the AP bot's bill_not_recorded check. They read email_uploads and email_attachments; turn off "
            "where those tables or their columns are missing."
        ),
    )
    # ── Gmail connector (gmail/): read-only mailbox access for the agent ──
    gmail_client_id: str = Field(default="", description="Google OAuth client id (web application) for Gmail.")
    gmail_client_secret: str = Field(default="", description="Google OAuth client secret for Gmail.")
    gmail_redirect_uri: str = Field(
        default="",
        description=(
            "Where Google sends the browser back, exactly as registered on the OAuth client: "
            "https://<host>/api/v1/gmail/callback, or http://localhost:<port>/api/v1/gmail/callback "
            "(Google allows plain HTTP only for localhost; reach a plain-HTTP server through an SSH tunnel)."
        ),
    )
    gmail_return_url: str = Field(default="", description="Site the person returns to after Google's sign-in, for example https://assistant.zereco.ai. Set it when the redirect address is on a different host than the chat page (EC2: the redirect is the AI server, the page is assistant.zereco.ai). Empty = return to the same host the callback ran on.")
    gmail_token_key: str = Field(
        default="",
        description="Fernet key that encrypts stored Gmail tokens and the sign-in state. Empty = Gmail is off.",
    )
    gmail_token_dir: str = Field(
        default="", description="Directory for encrypted Gmail tokens. Empty = <system temp>/accutax-gmail."
    )
    gmail_actions_enabled: bool = Field(
        default=False,
        description=(
            "Lets the agent prepare Gmail actions the person confirms on a card: a draft or reply saved to Gmail "
            "Drafts, labels / archive / mark read, and a ZIP of attachments. Asks Google for gmail.modify, so people "
            "connect Gmail again once. Never sends or deletes mail."
        ),
    )
    gmail_export_dir: str = Field(
        default="", description="Directory for ZIP exports of mail attachments. Empty = <system temp>/accutax-gmail-exports."
    )
    gmail_export_max_mb: int = Field(default=25, ge=1, le=200, description="Largest ZIP export of mail attachments, in MB.")
    # ── Outlook connector (outlook/): a person's own Outlook / Microsoft 365 mailbox, through Microsoft Graph ──
    outlook_client_id: str = Field(default="", description="Microsoft Entra application (client) id for Outlook.")
    outlook_client_secret: str = Field(default="", description="Client secret value of that Entra application.")
    outlook_redirect_uri: str = Field(
        default="",
        description=(
            "Where Microsoft sends the browser back, exactly as registered on the Entra app (platform Web): "
            "https://<host>/api/v1/outlook/callback, or http://localhost:<port>/api/v1/outlook/callback."
        ),
    )
    outlook_tenant: str = Field(
        default="common",
        description="Entra sign-in audience: common (work, school and personal accounts), organizations, or a tenant id.",
    )
    outlook_token_key: str = Field(
        default="",
        description="Fernet key that encrypts stored Outlook tokens and the sign-in state. Empty = Outlook is off.",
    )
    outlook_token_dir: str = Field(
        default="", description="Directory for encrypted Outlook tokens. Empty = <system temp>/accutax-outlook."
    )
    outlook_return_url: str = Field(default="", description="Site the person returns to after Microsoft's sign-in, for example https://assistant.zereco.ai. Set it when the redirect address is on a different host than the chat page (EC2: the redirect is the AI server, the page is assistant.zereco.ai). Empty = return to the same host the callback ran on.")
    outlook_actions_enabled: bool = Field(
        default=False,
        description=(
            "Lets the agent prepare Outlook actions the person confirms on a card: a draft or reply saved to Outlook "
            "Drafts, categories / folders / archive / mark read, and a ZIP of attachments. Asks Microsoft for "
            "Mail.ReadWrite, so people connect Outlook again once. Never sends or deletes mail."
        ),
    )
    # ── File connectors (files/, sharepoint/, gdrive/): read-only SharePoint / OneDrive and Google Drive ──
    sharepoint_enabled: bool = Field(
        default=False,
        description=(
            "Lets a person connect SharePoint and OneDrive (read only). Uses the Outlook Entra app and key: "
            "OUTLOOK_CLIENT_ID, OUTLOOK_CLIENT_SECRET, OUTLOOK_TOKEN_KEY and OUTLOOK_TENANT must be set. The Entra app "
            "needs the Files.Read.All and Sites.Read.All delegated permissions and one more redirect address "
            "(SHAREPOINT_REDIRECT_URI)."
        ),
    )
    sharepoint_redirect_uri: str = Field(
        default="",
        description=(
            "Redirect address of the SharePoint sign-in, registered on the Entra app. Empty = the Outlook redirect "
            "address with /outlook/callback replaced by /sharepoint/callback."
        ),
    )
    sharepoint_token_dir: str = Field(
        default="", description="Directory for encrypted SharePoint tokens. Empty = a sharepoint folder next to the Outlook one."
    )
    file_save_enabled: bool = Field(
        default=False,
        description=(
            "Lets the agent save a report made in chat to the person's SharePoint, OneDrive or Google Drive, after they "
            "click a card. Asks for write permissions at sign-in: Google drive.file (only files the app creates, saved "
            "in an 'Accutax AI Reports' folder) and Microsoft Files.ReadWrite.All (needs admin consent in the Entra "
            "app). Connections made before it was switched on must be reconnected. Needs the connectors above."
        ),
    )
    gdrive_enabled: bool = Field(
        default=False,
        description=(
            "Lets a person connect Google Drive (read only). Uses the Gmail Google client and key: GMAIL_CLIENT_ID, "
            "GMAIL_CLIENT_SECRET and GMAIL_TOKEN_KEY must be set. The Google project needs the Drive API on, the "
            "drive.readonly scope, and one more redirect address (GDRIVE_REDIRECT_URI)."
        ),
    )
    gdrive_redirect_uri: str = Field(
        default="",
        description=(
            "Redirect address of the Google Drive sign-in, registered on the Google client. Empty = the Gmail "
            "redirect address with /gmail/callback replaced by /gdrive/callback."
        ),
    )
    gdrive_token_dir: str = Field(
        default="", description="Directory for encrypted Google Drive tokens. Empty = a gdrive folder next to the Gmail one."
    )
    bot_scheduler_interval_seconds: int = Field(
        default=300,
        description="Seconds between bot scheduler cycles (at least 60).",
    )
    jwt_algorithm: str = Field(
        default="HS256",
        description="JWT signing algorithm.",
    )
    jwt_expiration_minutes: int = Field(
        default=60,
        description="JWT token validity in minutes.",
    )
    max_orgs_per_query: int = Field(
        default=5,
        description="Most organizations one request may name. Bounds fan-out cost and latency.",
    )
    multi_org_enabled: bool = Field(
        default=False,
        description=(
            "Allow one query to name several organizations (MULTI_ORG_ENABLED). "
            "Off: a request naming more than one organization is refused."
        ),
    )
    seed_test_users: str = Field(
        default="",
        description=(
            "JSON list of test accounts to create at startup, e.g. "
            '[{"name": "Demo", "email": "demo@x.com", "password": "...", "org_ids": [27]}]. '
            "Empty means no seeding and no startup writes to the database."
        ),
    )
    show_sql_traces: bool = Field(
        default=True,
        description="Whether to capture and return executed SQL traces in query responses.",
    )
    show_api_traces: bool = Field(
        default=True,
        description="Whether to capture and return executed Accutax REST API call traces (endpoint, params, status) in query responses.",
    )
    show_llm_traces: bool = Field(
        default=True,
        description="Whether to capture and return per-call Bedrock/Claude LLM traces (model, purpose, tokens, duration) in query responses.",
    )
    report_narrative_mode: str = Field(
        default="llm",
        description=(
            "How report files and the canvas get their written summary: 'llm' (a report "
            "narrator writes from the verified fact brief, template on failure), 'template' "
            "(deterministic sentences only, no model call)."
        ),
    )
    report_narrative_model_id: str = Field(
        default="",
        description="Bedrock model for report narration. Empty = BEDROCK_MODEL_ID (the primary model).",
    )
    report_narrative_timeout_seconds: float = Field(
        default=20.0,
        ge=1.0,
        description="Longest a report waits for its narrative before using the template instead.",
    )
    artifact_dir: str = Field(
        default="",
        description="Directory for generated report files, their specs and the audit log. Empty = <system temp>/accutax-artifacts.",
    )
    artifact_spec_retention_days: int = Field(
        default=30,
        ge=0,
        description="How long a report's validated spec is kept after its file expires, so the file can be regenerated.",
    )
    artifact_max_bytes: int = Field(
        default=25 * 1024 * 1024,
        ge=1024,
        description="Largest generated file the store accepts; a bigger render is refused rather than served.",
    )
    report_render_timeout_seconds: float = Field(
        default=45.0,
        ge=1.0,
        description="Longest one file format may take to render before the report goes out without it.",
    )
    artifact_ttl_seconds: int = Field(
        default=86_400,
        ge=60,
        description=(
            "How long a generated report file (PDF/XLSX/DOCX/...) stays downloadable. "
            "Download still requires the owning user and an allowed organization."
        ),
    )

    # ── Document upload in chat (docs/DOCUMENT_UPLOAD_PLAN.md) ──
    uploads_enabled: bool = Field(
        default=False,
        description="Turns file upload in chat on. Off by default: the paperclip is hidden and /uploads refuses.",
    )
    upload_users: str = Field(
        default="",
        description="Comma-separated emails or user ids who may upload while UPLOADS_ENABLED is on. Empty = everyone.",
    )
    upload_dir: str = Field(
        default="",
        description="Directory for uploaded files, their metadata and the audit log. Empty = <system temp>/accutax-uploads.",
    )
    upload_max_bytes: int = Field(default=10 * 1024 * 1024, ge=1024, description="Largest file accepted.")
    upload_max_pages: int = Field(default=20, ge=1, description="Most pages in one PDF.")
    upload_max_files: int = Field(default=3, ge=1, description="Most files attached to one question.")
    upload_daily_pages: int = Field(
        default=100,
        ge=1,
        description="Pages of PDF and image files one user may upload per day (UTC). Text files do not count.",
    )
    upload_extractor: str = Field(
        default="claude",
        description=(
            "Who reads scanned pages, photos and bills: 'claude' (Bedrock) or 'none' (only text files are read). "
            "The existing OCR service becomes a third value in phase 7."
        ),
    )
    upload_extract_model: str = Field(
        default="in.anthropic.claude-sonnet-5",
        description="Bedrock model that reads documents. India-region profile. Haiku 4.5 misread tax IDs in phase 0.",
    )
    upload_read_timeout_seconds: float = Field(
        default=180.0, gt=0, description="Longest wait for the model to read one document.")
    upload_read_workers: int = Field(default=4, ge=1, le=32, description="Documents read at the same time.")
    upload_read_max_tokens: int = Field(default=12000, ge=1000, le=32000, description="Longest record of one model call.")
    upload_chunk_pages: int = Field(
        default=5, ge=1, le=20,
        description=(
            "A PDF the model reads is cut into parts of this many pages, read at the same time and put back together: "
            "a 20-page statement does not fit one answer (phase 5: 240 lines gave no lines at all)."
        ),
    )

    # ── UAE VAT knowledge base (docs/product/VAT_KNOWLEDGE_BASE_PLAN.md) ──
    vat_kb_enabled: bool = Field(
        default=False,
        description="Answer UAE VAT law questions from the FTA document knowledge base, with cited sources.",
    )
    vat_kb_shadow: bool = Field(
        default=False,
        description=(
            "Detect and search VAT law questions in the background and log what would be used, "
            "without changing any answer. Ignored when vat_kb_enabled is on."
        ),
    )
    vat_kb_dir: str = Field(
        default="",
        description="Knowledge-base directory (documents.csv, pdfs/, builds/, CURRENT). Empty = feature unavailable.",
    )
    vat_kb_model_id: str = Field(
        default="",
        description="Bedrock model for VAT law answers. Empty = BEDROCK_MODEL_ID (the primary Sonnet model).",
    )
    vat_kb_refresh_days: int = Field(
        default=30,
        ge=0,
        description=(
            "Build the knowledge base when the folder has none, and rebuild it when the build is older "
            "than this many days (vat_kb/refresh.py). 0 = only by hand with the CLI."
        ),
    )
    vat_kb_refresh_hour_utc: int = Field(
        default=21,
        ge=0,
        le=23,
        description="UTC hour in which an old build may be rebuilt (21 = 01:00 UAE). A missing build is made at once.",
    )
    vat_kb_timeout_seconds: float = Field(
        default=3.0,
        ge=0.1,
        description="Longest the knowledge-base search may take before the answer falls back to the normal path.",
    )

    # ── Cube Core semantic layer (docs/CUBE_CORE_INTEGRATION_GUIDE_V2.md) ──
    cube_api_url: str = Field(
        default="http://127.0.0.1:4000",
        description="Cube API base URL. Cube listens on loopback only; never point this at a public host.",
    )
    cube_api_secret: str = Field(
        default="",
        description=(
            "HS256 secret shared with Cube (CUBEJS_API_SECRET), at least 32 characters. "
            "Deliberately no default: empty disables every Cube call."
        ),
    )
    cube_jwt_audience: str = Field(default="accutax-cube")
    cube_jwt_issuer: str = Field(default="gemini-brain")
    report_timezone: str = Field(
        default="Asia/Dubai",
        description="Time zone that turns period presets such as 'ytd' into dates.",
    )

    # ── Tool-using agent (docs/ai-architecture-review-2026-10.md section 6.3) ──
    agent_model_id: str = Field(
        default="",
        description="Bedrock model the agent plans and writes with. Empty = the Sonnet 5 profile (SONNET5_ID).",
    )
    agent_answer_model_id: str = Field(
        default="",
        description=(
            "Bedrock model that writes the answer after the tools have run (the planner picks the tools). "
            "Empty = the planner model. A faster model here cuts most of the agent's time."
        ),
    )
    agent_final_writer_max_chars: int = Field(
        default=48000,
        description=(
            "Largest input, in characters (system prompt plus conversation), that a write-only final writer such as "
            "Gemma 4 gets (agent/final_writer.py). Above it the planner's own answer is shown. About 4 characters a "
            "token: 48,000 keeps one question under Gemma 4's 16,000 input tokens a minute on the Gemini API."
        ),
    )
    agent_models: str = Field(
        default="sonnet-5",
        description=(
            "Comma-separated model keys users can pick (agent/models.py): sonnet-5, haiku-4.5, haiku-3, gemma-3, luna, gemma-4, gemma-4-31b, gemini-4-neon, gemini-4-carbon, gemini-4-hydrogen. "
            "The default (sonnet-5) is always offered. Switch a model on only after it passes the real and "
            "golden question sets. One model means no picker."
        ),
    )
    agent_gemma_model_id: str = Field(
        default="",
        description="Bedrock model id for the gemma-3 picker entry. Empty = GEMMA3_27B_ID (google.gemma-3-27b-it).",
    )
    agent_luna_model_id: str = Field(
        default="",
        description="Bedrock model id for the luna picker entry. Empty = LUNA_ID (in.openai.gpt-5.6-luna).",
    )
    # ── Google Gemini API (Gemma 4 / Gemini 4 picker models, reasoning/openai_compat_client.py) ──
    gemini_api_key: str = Field(
        default="",
        description="Google Gemini API key for picker models with ids 'gemini-api/...'. Empty = those models fail.",
    )
    gemini_openai_base_url: str = Field(
        default="https://generativelanguage.googleapis.com/v1beta/openai",
        description="OpenAI-compatible base URL of the Gemini API.",
    )
    gemini_timeout_seconds: float = Field(default=90.0, description="Read timeout of one Gemini API call.")
    gemini_max_attempts: int = Field(default=3, description="Tries per Gemini API call on 429/5xx (busy).")
    # ── OpenRouter (NVIDIA Nemotron picker models, reasoning/openai_compat_client.py) ──
    agent_nemotron_model_id: str = Field(
        default="",
        description=("Model id for the nemotron-3-ultra picker entry. Empty = NEMOTRON3_ULTRA_ID (paid). The ':free' "
                     "variant logs prompts: test orgs only, with OPENROUTER_DENY_DATA_COLLECTION=false."),
    )
    openrouter_api_key: str = Field(
        default="",
        description="OpenRouter API key for picker models with ids 'openrouter/...'. Empty = those models fail.",
    )
    openrouter_base_url: str = Field(
        default="https://openrouter.ai/api/v1", description="OpenAI-compatible base URL of OpenRouter.")
    openrouter_timeout_seconds: float = Field(default=90.0, description="Read timeout of one OpenRouter call.")
    openrouter_max_attempts: int = Field(default=3, description="Tries per OpenRouter call on 429/5xx (busy).")
    openrouter_output_cap: int = Field(
        default=8000, ge=0,
        description=("Smallest max_tokens sent to OpenRouter models. Nemotron's hidden reasoning counts against it, so "
                     "the agent's own 3,000 could cut answers off. 0 = send the caller's value."),
    )
    openrouter_reasoning_effort: str = Field(
        default="",
        description="reasoning.effort sent to OpenRouter models: minimal | low | medium | high. Empty = model default.",
    )
    openrouter_deny_data_collection: bool = Field(
        default=True,
        description=("Ask OpenRouter to route only to providers that do not store or train on prompts "
                     "(provider.data_collection=deny). Free ':free' model variants usually fail with this on."),
    )
    agent_prompt_rules_first: bool = Field(
        default=False,
        description=("Put the fixed agent rules before the date and the organization list in the system prompt, so the "
                     "start of the prompt is the same for every user and a provider's prompt cache can reuse it across "
                     "chats. Off until the eval shows the answers do not change."),
    )
    gemini_output_cap: int = Field(
        default=8000, ge=0,
        description=("Smallest max_tokens sent to Gemini models (not Gemma). Their hidden thinking counts against it, so the "
                     "agent's own 3,000 cut answers off mid-table. 0 = send the caller's value. It only raises the cap; "
                     "an answer still ends when the model finishes."),
    )
    gemini_effort_planner: str = Field(
        default="",
        description=("reasoning_effort sent to Gemini models (not Gemma) on calls that pick tools: none | minimal | low | "
                     "medium | high. Empty = send none (the model's own default, which thinks a lot). Hidden thinking "
                     "tokens are billed as output."),
    )
    gemini_effort_writer: str = Field(
        default="",
        description="reasoning_effort for Gemini models on the call that writes the answer. Empty = send none.",
    )
    agent_model_users: str = Field(
        default="",
        description=(
            "Comma-separated emails or user ids who may pick models other than the default. "
            "Empty = everyone who can use the agent."
        ),
    )
    chart_tool_enabled: bool = Field(
        default=False,
        description="Offer the make_chart tool: the model asks for a chart in any wording, beside the keyword detector.",
    )
    figure_sources_enabled: bool = Field(
        default=False,
        description="Underline figures found in the books in green; a click shows the report, line, period and date.",
    )
    agent_max_tool_calls: int = Field(default=9, ge=1, le=12)
    agent_deadline_seconds: float = Field(default=75.0, ge=5.0, le=120.0)
    agent_deadline_seconds_google: float = Field(
        default=120.0, ge=5.0, le=120.0,
        description="Time one question may take when a Google model (Gemma 4, Gemini 4) plans or writes: each of its "
                    "model calls takes 13-40 s, and a question needs 3-4. Other models keep AGENT_DEADLINE_SECONDS.")
    agent_deadline_seconds_mcp: float = Field(
        default=75.0, ge=5.0, le=95.0,
        description="Time one MCP connector question may take. Kept under the 100 s a Cloudflare tunnel waits.")
    aed_rates_file: str = Field(
        default="",
        description=(
            "JSON file of rates to AED kept by finance (see config/aed_rates.json). Empty uses the file that ships with the "
            "code, which holds only the official fixed USD rate."
        ),
    )
    agent_audit_log: str = Field(
        default="logs/agent_audit.jsonl",
        description=(
            "JSON-lines file of what the assistant flagged and what its guards did (VAT reviews, order-like text found in "
            "files or in the books, claims about the books that were not checked, a leaked prompt marker), relative to "
            "backend/. Ids, counts and document numbers only. Empty turns it off."
        ),
    )
    agent_answer_log: str = Field(
        default="",
        description=(
            "JSON-lines file with one line per agent answer (primary mode and preview), relative to backend/, "
            "for example logs/agent_answers.jsonl: masked question, user and organization ids, route, tool calls, "
            "figure check, time, tokens, cost, status and answer. Rotates at 50 MB, keeping 5 files. "
            "Empty (the default) turns it off."
        ),
    )
    usage_ledger: str = Field(
        default="",
        description=(
            "JSON-lines file with one line per piece of AI spend (an agent answer, a file read, a model call made "
            "outside both), relative to backend/, for example logs/ai_usage.jsonl: user, organizations, their owners "
            "and the owner charged, models, tokens, cost and credits (1 credit = $0.001). Records only; nothing is "
            "limited. Rotates at 50 MB, keeping 5 files. Empty (the default) turns it off."
        ),
    )
    usage_db: str = Field(
        default="off",
        description=("on: also write each piece of AI spend to the usage tables (scripts/ops/usage_limits.sql), "
                     "which the limits and the usage pages read. off (the default): the JSON-lines ledger only."),
    )
    usage_enforce: str = Field(
        default="off",
        description=("AI usage limits (docs/ORG_TOKEN_LIMITS_STRATEGY.md). off: no check. log: check and log what "
                     "would happen. soft: also show usage bars and warnings, block nothing. hard: also switch to the "
                     "lite model and block at the limits. Needs USAGE_DB=on."),
    )
    usage_timezone: str = Field(default="Asia/Dubai",
                                description="Time zone of the daily cap's midnight and the monthly bucket's first day.")
    usage_lite_model: str = Field(default="haiku-4.5",
                                  description="Model key (agent/models.py) that answers when an owner's bucket is used up.")
    usage_platform_alert_usd: float = Field(default=25.0, description="Platform AI spend a day (UTC) that raises an alert.")
    usage_platform_pause_usd: float = Field(
        default=100.0, description="Platform AI spend a day (UTC) at which AI pauses for everyone but super-admins.")
    usage_rate_per_minute: int = Field(default=5, description="Questions a user may send in one minute (USAGE_ENFORCE=hard).")
    usage_max_running: int = Field(
        default=1, ge=1, le=10,
        description="Questions one user may have running at the same time in the app (USAGE_ENFORCE=hard). 1 = one at a "
                    "time. Raise it where several people share one login, e.g. a demo or test server. The MCP connector "
                    "stays at one at a time.")
    usage_rate_per_minute_mcp: int = Field(
        default=15, ge=1,
        description="Questions a user may send in one minute through the MCP connector, where the host model asks "
                    "several in a row for one request. Still one at a time.")
    usage_admins: str = Field(
        default="", description=("Comma-separated emails or user ids who may open the AI usage admin page, besides "
                                 "users with is_super_admin."))

    # ── Privacy (PII plan) ─────────────────────────────────────
    pii_mode: str = Field(
        default="off",
        description=(
            "off | shadow | on. on: the agent sends the model placeholders ([SUPPLIER_3], [ORG_1], [TRN_2]) instead "
            "of names, contact details and identifiers, and puts the real values back in its tool calls and answer. "
            "shadow: builds the masked messages and lets PII_SENTINEL report them, but sends the originals. "
            "off: as before."
        ),
    )
    pii_sentinel: str = Field(
        default="off",
        description=(
            "off | report | strict. report: scan every Bedrock call just before it is sent and log the personal "
            "data it carries (kinds, counts, where; masked previews only) to PII_SENTINEL_LOG. strict (with "
            "PII_MODE=on): also hide anything it finds behind the request's placeholders before the call goes, so "
            "the answer still shows real values; logged as strict_hid. Neither blocks a call. Summarise with "
            "scripts/pii_leak_report.py."
        ),
    )
    pii_snapshots: str = Field(
        default="off",
        description=(
            "off | on. on: keep a before/after snapshot of every masked request (PII_MODE shadow or on) for the "
            "privacy page: what was sent to the model (plain) and what the request held (encrypted with "
            "PII_SNAPSHOT_KEY). See privacy/snapshots.py."
        ),
    )
    pii_badge: str = Field(
        default="on",
        description=(
            "on | off. on (with PII_MODE=on): every answer carries a privacy badge: how many names and IDs were "
            "hidden from the model, which ones in this question and answer, and what the model saw."
        ),
    )
    pii_card_guard: str = Field(
        default="on",
        description=(
            "on | off. on: a card number typed into the chat is removed from the question before the model, the "
            "saved chat or any log sees it, never put back, and the user is warned on screen (privacy/sensitive.py)."
        ),
    )
    pii_demo_orgs: str = Field(
        default="",
        description=(
            "Comma-separated organization ids the privacy page's live before/after demo may run on (admins in "
            "PII_SNAPSHOT_ADMINS only). Empty: any organization the admin can open."
        ),
    )
    pii_snapshot_users: str = Field(
        default="", description="Comma-separated user ids: keep snapshots only of their requests. Empty: everyone.")
    pii_snapshot_sample_pct: int = Field(default=100, ge=0, le=100,
                                         description="Share of selected requests that get a snapshot, in percent.")
    model_diagnostic_admins: str = Field(
        default="", description="Comma-separated user IDs or emails allowed to run paid model diagnostics. Empty disables access.")

    pii_snapshot_admins: str = Field(
        default="", description="Comma-separated emails or user ids that may open the privacy page. Empty: nobody.")
    pii_snapshot_key: str = Field(
        default="",
        description="Fernet key (cryptography.fernet.Fernet.generate_key()) for the raw side. Empty: raw not kept.",
    )
    pii_snapshot_dir: str = Field(default="logs/pii_snapshots",
                                  description="Directory for snapshots, relative to backend/.")
    pii_snapshot_raw_days: int = Field(default=7, ge=0, description="Days the encrypted raw side is kept.")
    pii_snapshot_days: int = Field(default=30, ge=0, description="Days the sent side is kept.")
    pii_sentinel_log: str = Field(
        default="logs/pii_sentinel.jsonl",
        description="JSON-lines file for PII_SENTINEL, relative to backend/. Rotates at 50 MB, keeping 5 files.",
    )

    # MCP connector for ChatGPT / Claude (python -m gemini_brain.mcp_server). It runs as its own process and
    # calls this API with the caller's own bearer, so org scoping, usage limits and audit stay in one place.
    mcp_host: str = Field(default="127.0.0.1", description="MCP server bind host. Public traffic comes via nginx.")
    mcp_port: int = Field(default=8012, description="MCP server port.")
    mcp_upstream_url: str = Field(
        default="http://127.0.0.1:8000",
        description="Base URL of this API as the MCP server reaches it (no /api/v1). On the VM: http://127.0.0.1:8010.",
    )
    mcp_public_url: str = Field(
        default="http://localhost:8012/mcp",
        description="The MCP endpoint as clients see it, e.g. https://mcp.accutax.ai/mcp. The OAuth resource id.",
    )
    mcp_issuer_url: str = Field(
        default="",
        description="OAuth authorization server that issues tokens for the MCP server. Empty: the public URL's origin.",
    )
    mcp_sign_in_url: str = Field(
        default="",
        description="Gateway mode only (AI_AUTH_MODE=gateway): where the MCP server sends people to sign in, e.g. "
                    "https://api.example.com/auth/mcp/login. That backend's MCP_CONNECTOR_CALLBACK_URL must be this "
                    "server's /oauth/callback.",
    )
    mcp_allowed_hosts: str = Field(
        default="",
        description="Comma-separated Host headers the MCP server accepts (DNS-rebinding guard). Empty: localhost only.",
    )
    mcp_answer_timeout_seconds: float = Field(default=240.0, gt=0,
                                              description="How long ask_accutax waits for the agent's answer.")
    mcp_max_table_rows: int = Field(default=50, ge=1, description="Rows per table returned to the host model.")
    mcp_state_dir: str = Field(
        default="data/mcp",
        description="OAuth clients and tokens of the MCP server (encrypted), relative to backend/. Keep it off git.",
    )
    mcp_redirect_hosts: str = Field(
        default="claude.ai,claude.com,chatgpt.com,chat.openai.com,localhost,127.0.0.1",
        description="Comma-separated hosts an OAuth client may register as redirect_uri. Anything else is refused.",
    )
    mcp_access_token_minutes: int = Field(default=60, ge=5, description="MCP OAuth access token lifetime.")
    mcp_refresh_token_days: int = Field(default=30, ge=1,
                                        description="MCP OAuth refresh token lifetime; the user signs in again after.")
    mcp_accept_api_tokens: bool = Field(
        default=True,
        description="Also accept a pasted Accutax AI bearer on /mcp (MCP Inspector, Claude Code). Off: OAuth only.",
    )
    mcp_full_detail_orgs: str = Field(
        default="",
        description="Comma-separated organization ids whose MCP answers keep real names and ID numbers, or '*' for "
                    "every organization. Every other organization's answers reach ChatGPT / Claude with placeholders "
                    "([SUPPLIER_1], [TRN_2]).",
    )
    mcp_max_output_chars: int = Field(default=24_000, ge=1_000,
                                      description="Longest tool result returned to the host model, in characters.")
    mcp_tool_calls_per_minute: int = Field(default=20, ge=1,
                                           description="MCP tool calls one user may make per minute, on this server.")
    mcp_tool_calls_per_day: int = Field(
        default=15, ge=0,
        description="MCP tool calls one user may make per day (midnight to midnight, UAE time), over all their "
                    "organizations and AI apps. Failed calls do not count. Separate from the app's AI usage limits. "
                    "0: no daily limit.",
    )
    mcp_audit_log: str = Field(
        default="logs/mcp_audit.jsonl",
        description="MCP audit log (JSON lines): who, which client, tool, organization, argument hash, outcome. "
                    "Relative to backend/. Empty: off.",
    )

    model_config = {
        # Anchored to the repository root rather than the process working
        # directory. A relative ".env" silently falls back to the defaults
        # below when the app is started from anywhere else — which points the
        # database at a host that does not exist, with no error until a query
        # runs and fails.
        "env_file": _ENV_FILE,
        "env_file_encoding": "utf-8",
        "case_sensitive": False,
        "extra": "ignore",
    }


# Module-level singleton — import this wherever config is needed.
settings = GeminiBrainSettings()

if settings.ai_auth_mode == "gateway":
    # Gateway mode has two independent service keys in its private JSON. Old
    # browser JWT and handoff credentials must not survive .env loading.
    for old_key in ("JWT_SECRET", "ACCUTAX_JWT_SECRET", "JWT_SECRET_KEY", "HANDOFF_SERVICE_KEY",
                    "ACCUTAX_AUTH_TOKEN", "ACCUTAX_SERVICE_EMAIL", "ACCUTAX_SERVICE_PASSWORD"):
        os.environ.pop(old_key, None)
    settings.jwt_secret = ""
    settings.accutax_jwt_secret = ""
    settings.handoff_service_key = None


if not _ENV_FILE.exists():
    logging.getLogger("gemini_brain.config").warning(
        "No .env found at %s — falling back to built-in defaults "
        "(db=%s@%s). Set DB_* environment variables explicitly if this is "
        "not what you intended.",
        _ENV_FILE, settings.db_name, settings.db_host,
    )
