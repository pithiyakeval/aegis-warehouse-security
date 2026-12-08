
"""Liveness and readiness."""
from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

import aegis
from aegis.bootstrap.container import VideoIntelligence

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


class LivenessResponse(BaseModel):
    status: Literal["alive"] = "alive"


@router.get("/health", response_model=HealthResponse, summary="Readiness: API and database",
            responses={503: {"model": HealthResponse, "description": "The database is unavailable"}})
def health(request: Request) -> JSONResponse:
    """Returns 200 only if the mission database answers a query; otherwise 503.
    No paths, settings or secrets are included."""
    store: VideoIntelligence | None = getattr(request.app.state, "store", None)
    available = store is not None and store.check_database()
    body = HealthResponse(status="ok" if available else "unavailable", database=DatabaseHealth(
        status="available" if available else "unavailable",
        persistent=store.is_persistent if store is not None and available else None))
    return JSONResponse(body.model_dump(), status_code=200 if available else 503)


@router.get("/health/live", response_model=LivenessResponse, summary="Liveness: the process is running")
def live() -> LivenessResponse:
    """Always 200 while the process serves requests. Does not check the database."""
    return LivenessResponse()
