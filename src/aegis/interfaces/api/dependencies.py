"""FastAPI dependency providers: resolve the application services opened by the lifespan.

The store (one SQLite connection, shared safely by an RLock) is created once per
process in ``app.lifespan`` and reused by every request; nothing here opens a
connection. Routers depend on these providers, never on infrastructure.
"""
from __future__ import annotations

from typing import Annotated

from fastapi import Depends, Request

from aegis.application.video import MissionIngestion
from aegis.application.video_queries import MissionQueries
from aegis.bootstrap.container import VideoIntelligence
from aegis.core.config import Settings
from aegis.core.exceptions import DatabaseUnavailableError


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


SettingsDep = Annotated[Settings, Depends(get_settings)]
QueriesDep = Annotated[MissionQueries, Depends(get_queries)]
IngestionDep = Annotated[MissionIngestion, Depends(get_ingestion)]
