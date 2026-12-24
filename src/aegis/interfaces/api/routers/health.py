
"""Liveness and readiness."""
from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

import aegis
from aegis.bootstrap.container import VideoIntelligence
from aegis.bootstrap.history import Jobs, Journal
from aegis.core.exceptions import DatabaseUnavailableError

API_VERSION = "1.0.0"

router = APIRouter(tags=["Health"])


class DatabaseHealth(BaseModel):
    status: Literal["available", "unavailable"]
    persistent: bool | None = Field(description="True when stored in a file (AEGIS_DATABASE_PATH); false "
                                                "when in memory (lost on restart); null when unavailable.")


class HealthResponse(BaseModel):
    name: str = "AEGIS API"
    api_version: str = API_VERSION
    app_version: str = aegis.__version__
    status: Literal["ok", "unavailable"]
    database: DatabaseHealth
    worker: str | None = None
    journal: Literal["durable", "session_only", "unavailable"] | None = None


class LivenessResponse(BaseModel):
    status: Literal["alive"] = "alive"


@router.get("/health", response_model=HealthResponse, summary="Readiness: API and database",
            responses={503: {"model": HealthResponse, "description": "The database is unavailable"}})
def health(request: Request) -> JSONResponse:
    """Check the mission database and the authenticated journal when enabled.
    No paths, settings or secrets are included."""
    store: VideoIntelligence | None = getattr(request.app.state, "store", None)
    available = store is not None and store.check_database()
    body = HealthResponse(status="ok" if available else "unavailable", database=DatabaseHealth(
        status="available" if available else "unavailable",
        persistent=store.is_persistent if store is not None and available else None))
    if request.app.state.directory:
        journal: Journal = request.app.state.journal
        body.journal = journal.readiness()
        body.worker = "unavailable"
        if body.journal == "durable":
            try:
                body.worker = str(Jobs(journal).metrics()["worker"])
            except DatabaseUnavailableError:
                body.journal = "unavailable"
        if body.journal == "unavailable":
            body.status = "unavailable"
    return JSONResponse(body.model_dump(exclude=set() if body.journal else {"journal", "worker"}),
                        status_code=200 if body.status == "ok" else 503)


@router.get("/health/live", response_model=LivenessResponse, summary="Liveness: the process is running")
def live() -> LivenessResponse:
    """Always 200 while the process serves requests. Does not check the database."""
    return LivenessResponse()
