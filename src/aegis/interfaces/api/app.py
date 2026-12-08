"""AEGIS REST API (FastAPI).

Run:  aegis-api
 or:  uvicorn aegis.interfaces.api.app:app --host 127.0.0.1 --port 8000

The API exposes the existing application services (``MissionIngestion``,
``MissionQueries``) built by ``bootstrap.build_video_intelligence``. It holds no
business rules. The database is ``AEGIS_DATABASE_PATH``, the same file the
dashboard uses. The API is NOT authenticated; keep it on localhost.
"""
from __future__ import annotations

import logging
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware

from aegis.bootstrap.container import build_video_intelligence
from aegis.core.config import Settings
from aegis.core.exceptions import ConfigurationError
from aegis.core.logging import configure_logging
from aegis.interfaces.api.errors import REQUEST_ID_HEADER, register_error_handlers
from aegis.interfaces.api.routers import frames, health, missions, telemetry
from aegis.interfaces.api.routers.health import API_VERSION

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

**Security.** There is no authentication. Run on localhost only.
"""

TAGS = [
    {"name": "Health", "description": "Liveness and database readiness."},
    {"name": "Missions", "description": "Create missions and move them through CREATED -> PROCESSING -> "
                                        "COMPLETED | FAILED. A CREATED mission may also be failed "
                                        "(aborted before it started)."},
    {"name": "Video Frames", "description": "Stored frames of a mission: list, filter, text search, lookup."},
    {"name": "Telemetry", "description": "Telemetry records, the mission timeline and correlation results."},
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
        log.error("mission database could not be opened", extra={"error_type": type(exc).__name__,
                                                                  "reason": str(exc)})
    else:
        log.info("AEGIS API ready", extra={"persistent": app.state.store.is_persistent,
                                           "environment": settings.environment})
        if not app.state.store.is_persistent:
            log.warning("AEGIS_DATABASE_PATH is not set: the API is using an IN-MEMORY database and "
                        "everything it stores is lost on restart")
    try:
        yield
    finally:
        if app.state.store is not None:
            app.state.store.close()
            app.state.store = None


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build the API. Settings default to the environment (``Settings.from_env()``)."""
    settings = settings or Settings.from_env()
    if settings.environment == "production" and not settings.is_persistent:
        raise ConfigurationError("AEGIS_ENV=production requires AEGIS_DATABASE_PATH to be a file; "
                                 "refusing to run the API on an in-memory database.")
    configure_logging(settings.log_level)

    app = FastAPI(title="AEGIS API", version=API_VERSION, description=DESCRIPTION, openapi_tags=TAGS,
                  lifespan=lifespan)
    app.state.settings = settings
    app.state.store = None

    if settings.api_cors_origins:          # no CORS headers at all unless origins are listed
        app.add_middleware(CORSMiddleware, allow_origins=list(settings.api_cors_origins),
                           allow_methods=["GET", "POST"], allow_headers=["Content-Type", REQUEST_ID_HEADER],
                           expose_headers=[REQUEST_ID_HEADER], allow_credentials=False)

    @app.middleware("http")
    async def request_id(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
        request.state.request_id = uuid.uuid4().hex
        response = await call_next(request)
        response.headers[REQUEST_ID_HEADER] = request.state.request_id
        return response

    register_error_handlers(app)
    for router in (health.router, missions.router, frames.router, telemetry.router):
        app.include_router(router, prefix=API_PREFIX)
    return app


app = create_app()
