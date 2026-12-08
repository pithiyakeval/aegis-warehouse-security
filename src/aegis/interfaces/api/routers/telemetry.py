"""Telemetry, the mission timeline, and frame-to-telemetry correlation."""
from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends

from aegis.interfaces.api.dependencies import IngestionDep, QueriesDep, SettingsDep
from aegis.interfaces.api.schemas.common import (
    MissionIdPath,
    PageParams,
    TimeRange,
    errors,
    page_meta,
    page_params,
    time_range,
)
from aegis.interfaces.api.schemas.frames import FrameCorrelation, FrameCorrelationPage
from aegis.interfaces.api.schemas.missions import TimelineResponse
from aegis.interfaces.api.schemas.telemetry import CorrelationRunResponse, TelemetryPage, TelemetryResponse

router = APIRouter(tags=["Telemetry"])


@router.get("/missions/{mission_id}/telemetry", response_model=TelemetryPage, summary="List telemetry",
            responses=errors(404, 422, 503))
def list_telemetry(mission_id: MissionIdPath, queries: QueriesDep,
                   paging: Annotated[PageParams, Depends(page_params)],
                   times: Annotated[TimeRange, Depends(time_range)]) -> TelemetryPage:
    """Telemetry records in time order. Values the drone did not report are null and listed in
    `missing_fields`; nothing is interpolated."""
    page = queries.telemetry(mission_id, start=times.start, end=times.end, limit=paging.page_size,
                             offset=paging.offset)
    return TelemetryPage(items=[TelemetryResponse.from_domain(r) for r in page.items],
                         pagination=page_meta(paging, page))


@router.get("/missions/{mission_id}/timeline", response_model=TimelineResponse, summary="Mission timeline",
            responses=errors(404, 422, 503))
def timeline(mission_id: MissionIdPath, queries: QueriesDep,
             paging: Annotated[PageParams, Depends(page_params)]) -> TimelineResponse:
    """Mission start, frames with their telemetry in time order, and how the mission ended."""
    t = queries.timeline(mission_id, limit=paging.page_size, offset=paging.offset)
    return TimelineResponse.from_domain(t, paging.meta(t.frames_total))


@router.get("/missions/{mission_id}/correlations", response_model=FrameCorrelationPage,
            summary="Frame-to-telemetry correlations", responses=errors(404, 422, 503))
def correlations(mission_id: MissionIdPath, queries: QueriesDep,
                 paging: Annotated[PageParams, Depends(page_params)]) -> FrameCorrelationPage:
    """The stored match for every frame, in time order. `correlation` is null for frames that have not
    been correlated yet (run `POST /correlate`)."""
    page = queries.search_frames(mission_id=mission_id, limit=paging.page_size, offset=paging.offset)
    return FrameCorrelationPage(items=[FrameCorrelation.from_view(v) for v in page.items],
                                pagination=page_meta(paging, page))


@router.post("/missions/{mission_id}/correlate", response_model=CorrelationRunResponse,
             summary="Re-run telemetry correlation", responses=errors(404, 422, 503))
def correlate(mission_id: MissionIdPath, ingestion: IngestionDep,
              settings: SettingsDep) -> CorrelationRunResponse:
    """Matches every frame to the mission's telemetry with the configured tolerance
    (`AEGIS_TELEMETRY_TOLERANCE_SECONDS`) and replaces the stored results. Deterministic and repeatable."""
    report = ingestion.correlate_mission(mission_id, settings.telemetry_tolerance)
    return CorrelationRunResponse.from_report(report)
