"""
app.py — FastAPI application factory with Swagger UI OpenAPI documentation, CORS support,
request correlation tracking, and global resilience exception handlers.
"""
from __future__ import annotations

import logging
import sys
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from gemini_brain.api.routes import router
from gemini_brain.config.settings import settings
from gemini_brain.resilience import (
    AppError,
    ErrorCode,
    HTTP_FOR_CODE,
    classify_exception,
    build_notice,
    normalize_envelope,
    new_request_id,
    notice_for,
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    handlers=[logging.StreamHandler(sys.stdout)],
)

logger = logging.getLogger("gemini_brain.api.app")

DESCRIPTION = """
### Accutax AI API

A tool-using agent on **Anthropic Claude (AWS Bedrock)** that answers questions about an organization's books, UAE VAT law and the Accutax app.

#### Key Features:
- **Tool-using agent**: Claude plans tool calls and writes the answer; figures come only from tool results, within a tool-call budget and a deadline.
- **Cube semantic layer**: financial figures (sales, purchases, VAT, payables, receivables, ledger, bank, inventory) are read through Cube, scoped to the organizations the user selected.
- **VAT knowledge base**: UAE VAT and e-invoicing law answered from Federal Tax Authority documents, with numbered, cited sources.
- **Reports, uploads and bots**: report files, documents attached in chat, and scheduled specialist agents.
- **Gateway authentication**: in production only the private Accutax API gateway may call this service.
- **Session memory**: persistent chat threads and history.

---
#### Interactive Swagger Documentation
- **Swagger UI**: `/docs`
- **ReDoc**: `/redoc`
"""


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Lifespan context manager: create DB tables and start background workers on startup, stop them on shutdown."""
    import os
    if os.getenv("NODE_ENV") == "production" and settings.ai_auth_mode != "gateway":
        raise RuntimeError("Production AI requires the authenticated private gateway")
    if settings.ai_auth_mode == "gateway":
        from gemini_brain.api.gateway_authority import load_gateway_configuration
        load_gateway_configuration(settings.ai_gateway_config_file)
    try:
        from gemini_brain.api.auth import init_auth_db
        init_auth_db()
    except Exception as e:
        logger.warning("Auth DB auto-initialization skipped or failed on startup: %s", e)

    try:
        from gemini_brain.memory.schema import initialize_tables
        initialize_tables()
    except Exception as e:
        logger.warning("Chat session tables auto-initialization skipped or failed on startup: %s", e)

    try:
        from gemini_brain.artifacts.store import start_sweeper
        start_sweeper()
    except Exception as e:
        logger.warning("Artifact TTL sweeper failed to start: %s", e)

    watchdog = None
    try:
        from gemini_brain.api.watchdog import Watchdog
        watchdog = Watchdog()
        watchdog.start()
    except Exception as e:
        logger.warning("API watchdog failed to start: %s", e)

    try:
        from gemini_brain.uploads.store import start_sweeper as start_upload_sweeper
        start_upload_sweeper()
        from gemini_brain.uploads.reader import recover_interrupted
        recover_interrupted()
    except Exception as e:
        logger.warning("Upload sweeper failed to start: %s", e)

    # UAE VAT knowledge base: load the build and embedding model in the background so the
    # first VAT question is not slowed by it. Does nothing unless VAT_KB_ENABLED / VAT_KB_SHADOW.
    try:
        from gemini_brain.vat_kb.augment import warm_up_in_background
        warm_up_in_background()
    except Exception as e:
        logger.warning("VAT knowledge base warm-up skipped: %s", e)

    # ...and build it when the folder has none (a new server), then keep it fresh monthly at night.
    try:
        from gemini_brain.vat_kb import refresh as vat_kb_refresh
        vat_kb_refresh.start(settings.vat_kb_dir, settings.vat_kb_enabled or settings.vat_kb_shadow,
                             settings.vat_kb_refresh_days, settings.vat_kb_refresh_hour_utc)
    except Exception as e:
        logger.warning("VAT knowledge base refresh failed to start: %s", e)

    # PII masking: the name-recognition model for questions, loaded in the background (privacy/ner.py).
    if (settings.pii_mode or "off").strip().lower() in ("shadow", "on"):
        try:
            import threading
            from gemini_brain.privacy import ner
            threading.Thread(target=ner.warm, name="pii-ner-warm", daemon=True).start()
        except Exception as e:
            logger.warning("PII name recognition warm-up skipped: %s", e)

    # Bots: due bots on their schedule and the poll for new bills and invoices. Off unless BOT_SCHEDULER_ENABLED.
    try:
        from gemini_brain.bots import scheduler as bot_scheduler
        bot_scheduler.start()
    except Exception as e:
        logger.warning("Bot scheduler failed to start: %s", e)

    yield
    if watchdog is not None:
        watchdog.stop()
    try:
        from gemini_brain.vat_kb import refresh as vat_kb_refresh
        vat_kb_refresh.stop()
    except Exception:
        pass
    try:
        from gemini_brain.bots import scheduler as bot_scheduler
        bot_scheduler.stop()
    except Exception:
        pass
    try:
        from gemini_brain.artifacts.store import stop_sweeper
        stop_sweeper()
    except Exception:
        pass
    try:
        from gemini_brain.uploads.store import stop_sweeper as stop_upload_sweeper
        stop_upload_sweeper()
    except Exception:
        pass


def create_app() -> FastAPI:
    """Create and configure the FastAPI web application instance."""
    app = FastAPI(
        title="Gemini Brain AI Orchestration Engine",
        description=DESCRIPTION,
        version="0.1.0",
        docs_url="/docs",
        redoc_url="/redoc",
        openapi_url="/openapi.json",
        lifespan=lifespan,
    )

    # ── Request Correlation Middleware ──────────────────────────────
    @app.middleware("http")
    async def correlation_id_middleware(request: Request, call_next):
        if settings.ai_auth_mode == 'gateway' and request.url.path.startswith('/api/v1/auth/'):
            return JSONResponse(status_code=401,content={"detail":"Sign in through the shared application session"})
        req_id = request.headers.get("X-Request-ID") or new_request_id()
        request.state.request_id = req_id
        response = await call_next(request)
        response.headers["X-Request-ID"] = req_id
        return response

    # ── Global Resilience Exception Handlers ────────────────────────
    @app.exception_handler(AppError)
    async def app_error_handler(request: Request, exc: AppError):
        req_id = getattr(request.state, "request_id", None) or new_request_id()
        status_code = HTTP_FOR_CODE.get(exc.code, 500)
        logger.warning("[%s] AppError (%s): %s", req_id, exc.code.value, exc.message)
        notice = build_notice(exc.code, subject="your records", request_id=req_id)
        envelope = normalize_envelope({
            "answer": notice["message"],
            "error": exc.code.value,
            "status": "failed",
            "notice": notice,
            "request_id": req_id,
        })
        return JSONResponse(status_code=status_code, content=envelope)

    @app.exception_handler(HTTPException)
    async def http_exception_handler(request: Request, exc: HTTPException):
        return JSONResponse(
            status_code=exc.status_code,
            content={"detail": exc.detail},
            headers=getattr(exc, "headers", None),
        )

    @app.exception_handler(RequestValidationError)
    async def validation_error_handler(request: Request, exc: RequestValidationError):
        req_id = getattr(request.state, "request_id", None) or new_request_id()
        logger.warning("[%s] RequestValidationError: %s", req_id, exc)
        notice = build_notice(ErrorCode.VALIDATION_FAILED, subject="your request", request_id=req_id)
        envelope = normalize_envelope({
            "answer": notice["message"],
            "error": ErrorCode.VALIDATION_FAILED.value,
            "status": "failed",
            "notice": notice,
            "request_id": req_id,
        })
        return JSONResponse(status_code=422, content=envelope)

    @app.exception_handler(Exception)
    async def unhandled_exception_handler(request: Request, exc: Exception):
        req_id = getattr(request.state, "request_id", None) or new_request_id()
        code = classify_exception(exc)
        logger.exception("[%s] Unhandled exception (%s): %s", req_id, code.value, exc)
        status_code = HTTP_FOR_CODE.get(code, 500)
        notice = build_notice(code, subject="your records", request_id=req_id)
        envelope = normalize_envelope({
            "answer": notice["message"],
            "error": code.value,
            "status": "failed",
            "notice": notice,
            "request_id": req_id,
        })
        return JSONResponse(status_code=status_code, content=envelope)

    # ── CORS Middleware Configuration ──────────────────────────────
    configured_origins = list(settings.cors_origins) if settings.cors_origins else []
    default_allowed = [
        "http://localhost:3000",
        "http://localhost:5173",
        "http://localhost:5175",
        "http://127.0.0.1:3000",
        "http://127.0.0.1:5173",
        "http://127.0.0.1:5175",
        "https://accutaxai.netlify.app",
        "https://accutax-bk-testing.netlify.app",
    ]
    origins = [] if settings.ai_auth_mode == "gateway" else list(dict.fromkeys(configured_origins + default_allowed))
    logger.info("Configuring CORS with origins: %s", origins)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=origins,
        allow_origin_regex=None if settings.ai_auth_mode == "gateway" else r"^https://.*\.netlify\.app$",
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # ── Include API Routers ─────────────────────────────────────────
    app.include_router(router)
    from gemini_brain.api.privacy_routes import router as privacy_router
    app.include_router(privacy_router)
    from gemini_brain.api.usage_routes import router as usage_router
    app.include_router(usage_router)
    from gemini_brain.api.bot_routes import router as bot_router
    app.include_router(bot_router)
    from gemini_brain.insights.routes import router as insight_router
    app.include_router(insight_router)
    from gemini_brain.api.action_routes import router as action_router
    app.include_router(action_router)
    from gemini_brain.api.mcp_routes import router as mcp_router
    app.include_router(mcp_router)
    from gemini_brain.api.glance_routes import router as glance_router
    app.include_router(glance_router)
    from gemini_brain.api.library_routes import router as library_router
    app.include_router(library_router)
    from gemini_brain.api.gmail_routes import router as gmail_router
    app.include_router(gmail_router)
    from gemini_brain.api.outlook_routes import router as outlook_router
    app.include_router(outlook_router)
    from gemini_brain import gdrive, sharepoint
    from gemini_brain.api.file_routes import build_router as file_router
    from gemini_brain.gdrive import oauth as gdrive_oauth, store as gdrive_store
    from gemini_brain.sharepoint import oauth as sharepoint_oauth, store as sharepoint_store
    app.include_router(file_router(sharepoint, sharepoint_oauth, sharepoint_store))
    app.include_router(file_router(gdrive, gdrive_oauth, gdrive_store))

    return app


# Singleton FastAPI app instance for Uvicorn ASGI server
app = create_app()
