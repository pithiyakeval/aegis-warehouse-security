"""FastAPI dependency providers: resolve the application services opened by the lifespan.

The store (one SQLite connection, shared safely by an RLock) is created once per
process in ``app.lifespan`` and reused by every request; nothing here opens a
connection. Routers depend on these providers, never on infrastructure.
"""
from __future__ import annotations

import ipaddress
from typing import Annotated

from fastapi import Depends, Request

from aegis.application.analyst import InvestigationAgent
from aegis.application.analyst.llm import ChatModel
from aegis.application.analyst.recovery import PendingInvestigations
from aegis.application.evidence import EvidenceService
from aegis.application.mission_analysis import MissionAnalysis
from aegis.application.video import MissionIngestion
from aegis.application.video_queries import MissionQueries
from aegis.bootstrap.container import (
    VideoIntelligence,
    build_analyst,
    build_chat_model,
    build_evidence_service,
    build_mission_analysis,
)
from aegis.core.config import Settings
from aegis.core.exceptions import DatabaseUnavailableError
from aegis.interfaces.api.errors import ApiError
from aegis.interfaces.api.security import authenticated_operator


def get_settings(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


def get_store(request: Request) -> VideoIntelligence:
    store: VideoIntelligence | None = getattr(request.app.state, "store", None)
    if store is None:
        raise DatabaseUnavailableError("The mission database could not be opened.")
    return store


def get_queries(store: Annotated[VideoIntelligence, Depends(get_store)]) -> MissionQueries:
    return store.queries


def get_ingestion(store: Annotated[VideoIntelligence, Depends(get_store)]) -> MissionIngestion:
    return store.ingestion


def get_evidence(store: Annotated[VideoIntelligence, Depends(get_store)]) -> EvidenceService:
    """The read-only evidence service over the store's connection (cheap: repositories only)."""
    return build_evidence_service(store)


def get_analysis(store: Annotated[VideoIntelligence, Depends(get_store)]) -> MissionAnalysis:
    return build_mission_analysis(store)


def get_chat_model(request: Request) -> ChatModel:
    """The configured language model. Tests may set ``app.state.chat_model`` to a scripted fake.

    Raises ``LLMUnavailableError`` (503) when the analyst is disabled (``AEGIS_LLM_PROVIDER=none``).
    """
    override: ChatModel | None = getattr(request.app.state, "chat_model", None)
    if override is not None:
        return override
    settings: Settings = request.app.state.settings
    return build_chat_model(settings)


def get_analyst(request: Request, store: Annotated[VideoIntelligence, Depends(get_store)],
                model: Annotated[ChatModel, Depends(get_chat_model)]) -> InvestigationAgent:
    """Use a request-local handoff to the journal for authenticated investigations."""
    user = request.state.user
    pending = request.app.state.pending_investigations
    if user is not None:
        pending = PendingInvestigations()
        request.state.pending = pending
    return build_analyst(store, model, pending=pending)


def is_loopback(host: str | None) -> bool:
    """True only for a literal loopback IP address (127.0.0.0/8, ::1). Names are not resolved."""
    if not host:
        return False
    try:
        return ipaddress.ip_address(host.strip("[]")).is_loopback
    except ValueError:
        return host == "localhost"


def require_local_client(request: Request) -> None:
    """Refuse a request whose client address is not loopback (D8: writes are localhost-only).

    The API has no authentication, so an analysis write is accepted only from this machine.
    """
    client = request.client.host if request.client else None
    if not is_loopback(client):
        raise ApiError(403, "LOCALHOST_ONLY", "This operation is accepted only from the local machine "
                                              "(the API has no authentication).")


def require_trusted_caller(request: Request) -> None:
    """Writes and the AI analyst: the OPERATOR key when authentication is enabled, otherwise only
    a client on this machine (D8). The security middleware has already refused missing or
    read-only keys; this is the route's own check, so a mounting mistake cannot open the route."""
    settings: Settings = request.app.state.settings
    if settings.api_auth_enabled:
        if not authenticated_operator(request):
            raise ApiError(403, "FORBIDDEN", "This operation needs the operator API key.")
        return
    require_local_client(request)


SettingsDep = Annotated[Settings, Depends(get_settings)]
QueriesDep = Annotated[MissionQueries, Depends(get_queries)]
IngestionDep = Annotated[MissionIngestion, Depends(get_ingestion)]
EvidenceDep = Annotated[EvidenceService, Depends(get_evidence)]
AnalysisDep = Annotated[MissionAnalysis, Depends(get_analysis)]
ChatModelDep = Annotated[ChatModel, Depends(get_chat_model)]
AnalystDep = Annotated[InvestigationAgent, Depends(get_analyst)]
