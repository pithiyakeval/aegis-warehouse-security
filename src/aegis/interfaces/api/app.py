"""AEGIS REST API (FastAPI).

Run:  aegis-api
 or:  uvicorn aegis.interfaces.api.app:app --host 127.0.0.1 --port 8000

The API exposes the existing application services (``MissionIngestion``,
``MissionQueries``, ``EvidenceService``, ``MissionAnalysis``) built by ``bootstrap``.
It holds no business rules. The database is the configured store (Turso in production, or
``AEGIS_DATABASE_PATH``), the same one the dashboard uses.

Authentication: protected routes require an individual identity and
``Authorization: Bearer <key>`` (see security and identity). Missing credentials deny access.
"""
from __future__ import annotations

import logging
import os
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware

from aegis.application.analyst.recovery import PendingInvestigations
from aegis.bootstrap.container import build_video_intelligence
from aegis.bootstrap.history import Journal
from aegis.core.config import Settings
from aegis.core.exceptions import ConfigurationError
from aegis.core.logging import configure_logging
from aegis.interfaces.api import investigations
from aegis.interfaces.api.dependencies import is_loopback
from aegis.interfaces.api.errors import REQUEST_ID_HEADER, register_error_handlers
from aegis.interfaces.api.identity import Directory, authorize
from aegis.interfaces.api.routers import (
    analysis,
    analyst,
    evidence,
    frames,
    health,
    incidents,
    missions,
    simulations,
    system,
    telemetry,
)
from aegis.interfaces.api.routers.health import API_VERSION
from aegis.interfaces.api.security import ApiKeys, RateLimiter, security_middleware

log = logging.getLogger(__name__)

API_PREFIX = "/api/v1"

DESCRIPTION = """
REST API for AEGIS stored drone missions: missions, video frames, telemetry, the mission
timeline and frame-to-telemetry correlation.

**Data is stored or simulated, not live.** No drone, camera or video stream is connected.
Frame `description` is text supplied with the frame (simulated perception), not computer
vision; frame search is plain-text search over that text. The demo mission `AEGIS-DEMO-001`
is generated data (`simulated: true`), loaded with `scripts/load_demo_mission.py`.

**Timestamps.** Event times (`started_at`, `ended_at`, frame and telemetry `timestamp`,
`start_time`/`end_time` filters) are **site-local ISO 8601 without a UTC offset**, e.g.
`2026-12-08T00:30:00`. AEGIS does not convert or assume a timezone, and values with an
offset are rejected with 422. `correlated_at` is a system time in UTC.

**Pagination.** List endpoints take `page` (from 1) and `page_size` (1-100, default 20) and
return `{"items": [...], "pagination": {"page", "page_size", "total_items", "total_pages"}}`.

**Errors.** Every error is `{"error": {"code", "message", "details"}}` with a stable `code`
(e.g. `MISSION_NOT_FOUND`, `INVALID_STATE_TRANSITION`, `VALIDATION_ERROR`). Every response
carries an `X-Request-ID` header.

**Security analysis and evidence.** A finished, correlated mission can be analysed by the
deterministic pipeline (keyword reader over the frame TEXT, security rules, incident
correlation); no language model and no computer vision are involved. Stored results are read
as incidents, dossiers, frame evidence, a derived event timeline and an evidence-ID resolver.
Every record has a stable evidence ID and every response states its provenance and limitations.

**Security.** /health and /health/live remain public. Supply AEGIS_API_KEY or AEGIS_API_READ_KEY
as Authorization: Bearer <key>. API requests require both a server bearer key
and an individual credential in X-Aegis-Identity. The read key limits requests to reads.
Mission grants restrict data and operations even with the operator key. Ask and resume require
operator permissions. Resume also requires the original user. Requests are rate limited per
service key with a lower limit for investigations (429 RATE_LIMITED with Retry-After).
The legacy single-tenant mode is reserved for isolated embedded development fixtures.

**AI analyst.** `POST /missions/{mission_id}/analyst/questions` sends the question to the
configured language model (Ollama or Groq, native tool calling). The model chooses read-only evidence
tools; AEGIS executes them through the same services as this API, then validates every
evidence ID the model cites. The model never reads the database directly. When the model is
unavailable the answer is `503 LLM_UNAVAILABLE`; nothing is faked.
"""

TAGS = [
    {"name": "Health", "description": "Liveness and database readiness."},
    {"name": "Missions", "description": "Create missions and move them through CREATED -> PROCESSING -> "
                                        "COMPLETED | FAILED. A CREATED mission may also be failed "
                                        "(aborted before it started)."},
    {"name": "Video Frames", "description": "Stored frames of a mission: list, filter, text search, lookup."},
    {"name": "Telemetry", "description": "Telemetry records, the mission timeline and correlation results."},
    {"name": "Analysis", "description": "The stored deterministic security analysis of a mission, and "
                                        "(localhost only) running it."},
    {"name": "Incidents", "description": "Stored mission incidents: list, evidence dossier and read-only "
                                         "human review."},
    {"name": "Evidence", "description": "Derived event timeline, frame evidence and the evidence-ID "
                                        "resolver."},
    {"name": "AI Analyst", "description": "(Localhost only) A language model that investigates a mission "
                                          "by calling read-only evidence tools and answers with validated "
                                          "evidence citations."},
]


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Open ONE mission store for the process and close it on shutdown.

    If the database cannot be opened (locked, unreadable, newer schema), the API still
    starts so liveness works, but health reports 503 and data endpoints return
    ``DATABASE_UNAVAILABLE``. The cause is logged; nothing falls back to memory.
    """
    settings: Settings = app.state.settings
    try:
        app.state.store = build_video_intelligence(settings)
    except Exception as exc:          # startup must not crash on a bad database; it is reported instead
        app.state.store = None
        log.error("mission database could not be opened", extra={"error_type": type(exc).__name__})
    else:
        log.info("Mission database opened", extra={"persistent": app.state.store.is_persistent,
                                           "database_backend": settings.database_backend_name,
                                           "environment": settings.environment})
        if not app.state.store.is_persistent:
            log.warning("AEGIS_DATABASE_PATH is not set: the API is using an IN-MEMORY database and "
                        "everything it stores is lost on restart")
    journal = Journal.configured(settings) if app.state.directory else Journal(None)
    app.state.journal = journal
    if app.state.directory:
        mode = journal.readiness()
        if mode == "unavailable":
            log.error("Analyst journal unavailable. Check storage configuration and permissions.")
        else:
            log.info("Analyst journal initialized", extra={"journal_mode": mode})
    try:
        yield
    finally:
        if journal.session is not None:
            journal.session.close()
        if app.state.store is not None:
            app.state.store.close()
            app.state.store = None


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build the API. Settings default to the environment (``Settings.from_env()``)."""
    embedded = settings is not None
    settings = settings or Settings.from_env()
    if settings.environment == "production" and not settings.is_persistent:
        raise ConfigurationError("AEGIS_ENV=production requires persistent storage "
                                 "(AEGIS_DATABASE_BACKEND=turso with its credentials, or AEGIS_DATABASE_PATH "
                                 "set to a file on a persistent disk); refusing to run the API on an "
                                 "in-memory database.")
    loopback = is_loopback(settings.api_host)
    if settings.environment == "production" and not loopback and not settings.api_auth_enabled:
        raise ConfigurationError("AEGIS_ENV=production on a non-loopback AEGIS_API_HOST requires "
                                 "AEGIS_API_KEY; refusing to serve mission data and writes without "
                                 "authentication.")
    configure_logging(settings.log_level)

    raw = os.environ.get("AEGIS_IDENTITIES")
    directory = Directory(raw) if raw is not None else None
    app = FastAPI(dependencies=[Depends(authorize)],
                  title="AEGIS API", version=API_VERSION, description=DESCRIPTION, openapi_tags=TAGS,
                  lifespan=lifespan)
    app.state.settings = settings
    app.state.directory = directory
    app.state.isolated_demo = (
        embedded and settings.environment == "development" and directory is None and not settings.uses_turso
        and os.environ.get("AEGIS_ISOLATED_DEMO") == "1"
    )
    app.state.store = None
    # Only isolated single-tenant fixtures use a shared in-process recovery map.
    app.state.pending_investigations = PendingInvestigations()
    keys = ApiKeys(settings.api_key, settings.api_read_key)

    # Middleware runs outermost-last-added: CORS (outermost, so even 401/429 carry CORS headers and
    # preflights are answered first), then the request ID, then authentication/rate limits/headers.
    app.middleware("http")(security_middleware(settings, keys, RateLimiter()))

    @app.middleware("http")
    async def request_id(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
        request.state.request_id = uuid.uuid4().hex
        response = await call_next(request)
        response.headers[REQUEST_ID_HEADER] = request.state.request_id
        return response

    if settings.api_cors_origins:          # no CORS headers at all unless origins are listed
        app.add_middleware(CORSMiddleware, allow_origins=list(settings.api_cors_origins),
                           allow_methods=["GET", "POST"],
                           allow_headers=["Authorization", "Content-Type", REQUEST_ID_HEADER],
                           expose_headers=[REQUEST_ID_HEADER, "Retry-After"], allow_credentials=False)

    register_error_handlers(app)
    for router in (health.router, missions.router, frames.router, telemetry.router, analysis.router,
                   incidents.router, evidence.router, system.router):
        app.include_router(router, prefix=API_PREFIX)
    # D8: without authentication the analysis write and the analyst (which spends LLM compute) exist
    # only on a loopback-bound API; with it they need the operator key (require_trusted_caller).
    if (loopback and settings.environment == "development" and settings.api_auth_enabled
            and settings.is_persistent and not settings.uses_turso):
        app.include_router(simulations.router, prefix=API_PREFIX)
    if loopback or settings.api_auth_enabled:
        app.include_router(analysis.write_router, prefix=API_PREFIX)
        app.include_router(analyst.router, prefix=API_PREFIX)
        if directory is not None:
            app.include_router(investigations.router, prefix=API_PREFIX)
    else:
        log.warning("AEGIS_API_HOST is not a loopback address and AEGIS_API_KEY is not set: the analysis "
                    "write and AI analyst endpoints are disabled")
    log.info("AEGIS API security", extra={"authentication": settings.api_auth_enabled,
                                          "read_only_key": settings.api_read_key is not None,
                                          "loopback": loopback,
                                          "cors_origins": len(settings.api_cors_origins)})
    return app


app = create_app()
