"""System status (G3, 2026-12-16): configuration and component status for the operations console.

Read-only and secret-free: no key, token, fingerprint, URL, path or host is returned. It runs one
database check (as ``/health``) and reads the schema version. It never calls a language-model
provider: reachability is probed only by the operator-only ``GET /analyst/status``.
"""
from __future__ import annotations

from datetime import UTC, datetime

from fastapi import APIRouter, Request

import aegis
from aegis.application.system_status import (
    DECLARED_INTEGRATIONS,
    ComponentState,
    ComponentStatus,
    analyst_configuration,
    probe,
)
from aegis.bootstrap.container import LATEST_SCHEMA_VERSION, VideoIntelligence, schema_version_of
from aegis.interfaces.api.dependencies import SettingsDep, is_loopback
from aegis.interfaces.api.routers.health import API_VERSION
from aegis.interfaces.api.schemas.common import errors
from aegis.interfaces.api.schemas.system import (
    AccessInfo,
    AnalystInfo,
    ApiInfo,
    ComponentInfo,
    DatabaseInfo,
    SystemStatusResponse,
)
from aegis.interfaces.api.security import FAILED_AUTH_PER_MINUTE, Principal

router = APIRouter(tags=["Health"])

LIMITATIONS = (
    "Configuration only: the language-model provider is not called here. GET /analyst/status probes it "
    "(operator key).",
    "The API keeps no metrics, request log or error history; request IDs are returned with each response "
    "but not stored.",
    "Rate limits are counted per process: a restart or a second instance starts them afresh. Remaining "
    "headroom is not reported.",
    "Integrations marked as declared are facts about this build, not live checks.",
)


def _mission_store(store: VideoIntelligence | None, allowed: frozenset[str] | None = None) -> ComponentStatus:
    def check() -> tuple[ComponentState, str]:
        if store is None or not store.check_database():
            return ComponentState.ERROR, "The mission database did not answer a test query."
        total = store.queries.list_missions(limit=1, allowed=allowed).total
        kind = "persistent" if store.is_persistent else "in-memory (lost on restart)"
        return ComponentState.CONNECTED, f"{total} mission(s) stored; {kind} database."
    return probe("Mission store", check)


def _schema_version(store: VideoIntelligence | None) -> int | None:
    if store is None:
        return None
    try:
        return schema_version_of(store)
    except Exception:              # a diagnostic report must answer; unavailable is reported as null
        return None


@router.get("/system/status", response_model=SystemStatusResponse,
            summary="Configuration and component status (read key; no secrets)", responses=errors(401))
def system_status(request: Request, settings: SettingsDep) -> SystemStatusResponse:
    """What AEGIS is configured to do: versions, database backend and schema, authentication mode and
    limits, the caller's own role, the analyst's provider chain (configured, not probed) and the
    status of each component. Answers 200 even when the database is unavailable."""
    store: VideoIntelligence | None = getattr(request.app.state, "store", None)
    allowed = request.state.user.missions if request.state.user else None
    available = store is not None and store.check_database()
    principal = getattr(request.state, "principal", None)
    loopback = is_loopback(settings.api_host)
    return SystemStatusResponse(
        checked_at=datetime.now(UTC),
        api=ApiInfo(api_version=API_VERSION, app_version=aegis.__version__, environment=settings.environment,
                    log_level=settings.log_level),
        database=DatabaseInfo(status="available" if available else "unavailable",
                              backend="turso" if settings.database_backend_name == "turso" else "sqlite",
                              persistent=settings.is_persistent,
                              schema_version=_schema_version(store) if available else None,
                              expected_schema_version=LATEST_SCHEMA_VERSION),
        access=AccessInfo(authentication=settings.api_auth_enabled,
                          read_key_configured=settings.api_read_key is not None,
                          caller_role=principal.role if isinstance(principal, Principal) else None,
                          loopback_bound=loopback, cors_origins=len(settings.api_cors_origins),
                          rate_limit_per_minute=settings.api_rate_limit_per_minute,
                          analyst_rate_limit_per_minute=settings.api_analyst_rate_limit_per_minute,
                          failed_auth_limit_per_minute=FAILED_AUTH_PER_MINUTE,
                          rate_limit_scope="per key, per API process (enforced only with authentication)"),
        analyst=AnalystInfo.of(analyst_configuration(settings),
                               routes_available=loopback or settings.api_auth_enabled,
                               status_requires=("the operator key" if settings.api_auth_enabled
                                                else "a client on the API's own machine" if loopback
                                                else "nobody: the analyst routes are off")),
        components=[ComponentInfo.of(c) for c in (_mission_store(store, allowed), *DECLARED_INTEGRATIONS)],
        limitations=list(LIMITATIONS),
    )
