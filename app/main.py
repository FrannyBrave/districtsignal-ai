"""FastAPI entry point.  Run with:  uvicorn app.main:app --reload"""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.api.routes import companies, crm, districts, health, monitoring, signals, webhooks
from app.config import get_settings
from app.integrations.claude.extractor import (
    ExtractionAuthError,
    ExtractionError,
    ExtractionNotConfiguredError,
    ExtractionRateLimitError,
    ExtractionRefusedError,
    build_extractor,
)
from app.integrations.hubspot.client import HubSpotClient
from app.integrations.hubspot.errors import (
    HubSpotAuthError,
    HubSpotConfigError,
    HubSpotError,
    HubSpotNotFoundError,
    HubSpotPermissionError,
    HubSpotRateLimitError,
    HubSpotTimeoutError,
    HubSpotValidationError,
    HubSpotWritesDisabledError,
)
from app.logging_config import configure_logging
from app.services.datasets import DatasetError
from app.services.monitoring import api_call_recorder
from app.storage.db import connect, init_db, load_snapshot

logger = logging.getLogger(__name__)

# Which HTTP status *our* API returns for each HubSpot failure, and a stable error code.
# 502/504 mean "the upstream service failed", not "your request to us was wrong".
ERROR_MAP: list[tuple[type[HubSpotError], int, str]] = [
    (HubSpotConfigError, 503, "hubspot_not_configured"),
    (HubSpotAuthError, 502, "hubspot_auth_failed"),
    (HubSpotPermissionError, 502, "hubspot_missing_scopes"),
    (HubSpotNotFoundError, 404, "not_found"),
    (HubSpotValidationError, 422, "hubspot_validation_error"),
    (HubSpotRateLimitError, 429, "hubspot_rate_limited"),
    (HubSpotTimeoutError, 504, "hubspot_timeout"),
    (HubSpotWritesDisabledError, 403, "writes_disabled"),
]

EXTRACTION_ERROR_MAP: list[tuple[type[ExtractionError], int, str]] = [
    (ExtractionNotConfiguredError, 503, "claude_not_configured"),
    (ExtractionAuthError, 502, "claude_auth_failed"),
    (ExtractionRateLimitError, 429, "claude_rate_limited"),
    (ExtractionRefusedError, 422, "claude_refused"),
]


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    configure_logging(settings.log_level)
    if settings.demo_mode:
        load_snapshot(settings.demo_snapshot_path, settings.database_path)
    app.state.api_call_recorder = api_call_recorder(settings.database_path)
    app.state.hubspot_client = HubSpotClient(settings, on_call=app.state.api_call_recorder)
    app.state.signal_extractor = build_extractor(
        enabled=settings.claude_extraction_enabled,
        api_key=settings.anthropic_api_key.get_secret_value() if settings.anthropic_api_key else None,
        model=settings.claude_model,
        effort=settings.claude_effort,
        timeout=settings.claude_timeout_seconds,
        max_tokens=settings.claude_max_tokens,
    )
    conn = connect(settings.database_path)
    init_db(conn)
    conn.close()
    logger.info(
        "startup: demo_mode=%s hubspot api_version=%s token_configured=%s writes_allowed=%s claude_extraction=%s db=%s",
        settings.demo_mode,
        settings.hubspot_api_version,
        settings.hubspot_access_token is not None,
        settings.hubspot_allow_writes,
        app.state.signal_extractor is not None,
        settings.database_path,
    )
    yield
    app.state.hubspot_client.close()
    app.state.api_call_recorder.flush()


def create_app() -> FastAPI:
    app = FastAPI(title="DistrictSignal AI", version="0.1.0", lifespan=lifespan)
    app.include_router(health.router)
    app.include_router(companies.router)
    app.include_router(districts.router)
    app.include_router(signals.router)
    app.include_router(crm.router)
    app.include_router(webhooks.router)
    app.include_router(monitoring.router)

    @app.middleware("http")
    async def demo_read_only(request: Request, call_next):
        if get_settings().demo_mode and request.method not in ("GET", "HEAD", "OPTIONS"):
            return JSONResponse(status_code=403, content={"error": {
                "code": "demo_read_only", "message": "Public demo is read-only: recorded results, no live calls."}})
        response = await call_next(request)
        recorder = getattr(request.app.state, "api_call_recorder", None)
        if recorder is not None:
            recorder.flush()  # the request's own DB connection is closed by now
        return response

    @app.exception_handler(HubSpotError)
    async def handle_hubspot_error(request: Request, exc: HubSpotError) -> JSONResponse:
        status, code = 502, "hubspot_error"
        for error_type, mapped_status, mapped_code in ERROR_MAP:
            if isinstance(exc, error_type):
                status, code = mapped_status, mapped_code
                break
        headers = {}
        if isinstance(exc, HubSpotRateLimitError) and exc.retry_after:
            headers["Retry-After"] = exc.retry_after
        return JSONResponse(
            status_code=status,
            headers=headers,
            content={
                "error": {
                    "code": code,
                    "message": exc.message,
                    "hubspot_status": exc.status_code,
                    "correlation_id": exc.correlation_id,
                }
            },
        )

    @app.exception_handler(ExtractionError)
    async def handle_extraction_error(request: Request, exc: ExtractionError) -> JSONResponse:
        status, code = 502, "claude_error"
        for error_type, mapped_status, mapped_code in EXTRACTION_ERROR_MAP:
            if isinstance(exc, error_type):
                status, code = mapped_status, mapped_code
                break
        return JSONResponse(status_code=status, content={"error": {"code": code, "message": str(exc)}})

    @app.exception_handler(DatasetError)
    async def handle_dataset_error(request: Request, exc: DatasetError) -> JSONResponse:
        return JSONResponse(status_code=500, content={"error": {"code": "dataset_error", "message": str(exc)}})

    return app


app = create_app()
