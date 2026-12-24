"""Mission management. Each route calls one application use case; lifecycle rules stay in the domain."""
from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response, status

from aegis.application.video import IngestOutcome
from aegis.application.video_queries import MissionQueries
from aegis.core.exceptions import MissionNotFoundError
from aegis.interfaces.api.dependencies import IngestionDep, QueriesDep
from aegis.interfaces.api.identity import check_owner, scope
from aegis.interfaces.api.schemas.common import MissionIdPath, PageParams, errors, page_meta, page_params
from aegis.interfaces.api.schemas.missions import (
    MissionComplete,
    MissionCreate,
    MissionDetail,
    MissionFail,
    MissionPage,
    MissionResponse,
    MissionStart,
)

router = APIRouter(tags=["Missions"])


def _detail(queries: MissionQueries, mission_id: str) -> MissionDetail:
    summary = queries.get_mission(mission_id)
    if summary is None:
        raise MissionNotFoundError(mission_id)
    return MissionDetail.from_summary(summary)


@router.get("/missions", response_model=MissionPage, summary="List missions", responses=errors(422, 503))
def list_missions(request: Request, queries: QueriesDep,
                  paging: Annotated[PageParams, Depends(page_params)]) -> MissionPage:
    """Missions, most recently started first (missions not started yet come last)."""
    page = queries.list_missions(allowed=scope(request), limit=paging.page_size, offset=paging.offset)
    return MissionPage(items=[MissionResponse.from_domain(m) for m in page.items],
                       pagination=page_meta(paging, page))


@router.post("/missions", response_model=MissionDetail, status_code=status.HTTP_201_CREATED,
             summary="Create a mission", responses={
                 200: {"model": MissionDetail,
                       "description": "Identical mission already exists (safe retry)"},
                 **errors(409, 422, 503)})
def create_mission(body: MissionCreate, ingestion: IngestionDep, queries: QueriesDep,
                   response: Response, request: Request) -> MissionDetail:
    """Creates a mission in status CREATED. Idempotent: sending the same mission again returns 200 and
    changes nothing; the same ID with different details is a 409 `CONFLICTING_RECORD`."""
    check_owner(request, body.mission_id)
    result = ingestion.create_mission(body.to_domain())
    if result.outcome is IngestOutcome.DUPLICATE:
        response.status_code = status.HTTP_200_OK
    response.headers["Location"] = f"/api/v1/missions/{result.record_id}"
    return _detail(queries, result.record_id)


@router.get("/missions/{mission_id}", response_model=MissionDetail, summary="Get a mission",
            responses=errors(404, 422, 503))
def get_mission(mission_id: MissionIdPath, queries: QueriesDep) -> MissionDetail:
    """Mission details with telemetry count and correlation summary."""
    return _detail(queries, mission_id)


@router.post("/missions/{mission_id}/start", response_model=MissionDetail, summary="Start a mission",
             responses=errors(404, 409, 422, 503))
def start_mission(mission_id: MissionIdPath, body: MissionStart, ingestion: IngestionDep,
                  queries: QueriesDep) -> MissionDetail:
    """CREATED -> PROCESSING. Repeating with the same `started_at` is a no-op."""
    ingestion.start_mission(mission_id, body.started_at)
    return _detail(queries, mission_id)


@router.post("/missions/{mission_id}/complete", response_model=MissionDetail, summary="Complete a mission",
             responses=errors(404, 409, 422, 503))
def complete_mission(mission_id: MissionIdPath, body: MissionComplete, ingestion: IngestionDep,
                     queries: QueriesDep) -> MissionDetail:
    """PROCESSING -> COMPLETED. Refused (409) if `ended_at` is before the start or the last frame.
    Repeating with the same `ended_at` is a no-op."""
    ingestion.complete_mission(mission_id, body.ended_at)
    return _detail(queries, mission_id)


@router.post("/missions/{mission_id}/fail", response_model=MissionDetail, summary="Fail a mission",
             responses=errors(404, 409, 422, 503))
def fail_mission(mission_id: MissionIdPath, body: MissionFail, ingestion: IngestionDep,
                 queries: QueriesDep) -> MissionDetail:
    """CREATED or PROCESSING -> FAILED, recording when and why."""
    ingestion.fail_mission(mission_id, body.ended_at, body.reason)
    return _detail(queries, mission_id)
