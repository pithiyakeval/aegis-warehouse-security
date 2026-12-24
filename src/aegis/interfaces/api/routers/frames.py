"""Video frames: list, filter, plain-text search and lookup."""
from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request

from aegis.application.video_queries import MissionQueries
from aegis.interfaces.api.dependencies import QueriesDep
from aegis.interfaces.api.errors import ApiError
from aegis.interfaces.api.identity import check_record
from aegis.interfaces.api.schemas.common import (
    FrameIdPath,
    MissionIdPath,
    PageParams,
    TimeRange,
    errors,
    page_meta,
    page_params,
    time_range,
)
from aegis.interfaces.api.schemas.frames import FramePage, FrameResponse

router = APIRouter(tags=["Video Frames"])

LocationQuery = Annotated[str | None, Query(min_length=1, max_length=64,
                                            description="Exact location named by the frame, e.g. `Gate A`.")]
TEXT_HELP = ("Case-insensitive substring of the frame description. This is plain-text search over the "
             "stored text; it is NOT object detection or semantic search.")
SearchQuery = Annotated[str | None, Query(min_length=1, max_length=200, description=TEXT_HELP)]


def _frames(queries: MissionQueries, mission_id: str, paging: PageParams, times: TimeRange,
            location: str | None, text: str | None) -> FramePage:
    page = queries.search_frames(mission_id=mission_id, start=times.start, end=times.end,
                                 location_id=location, text=text, limit=paging.page_size,
                                 offset=paging.offset)
    return FramePage(items=[FrameResponse.from_view(v) for v in page.items],
                     pagination=page_meta(paging, page))


@router.get("/missions/{mission_id}/frames", response_model=FramePage, summary="List a mission's frames",
            responses=errors(404, 422, 503))
def list_frames(mission_id: MissionIdPath, queries: QueriesDep,
                paging: Annotated[PageParams, Depends(page_params)],
                times: Annotated[TimeRange, Depends(time_range)], location: LocationQuery = None,
                search: SearchQuery = None) -> FramePage:
    """Frames in time order, optionally filtered by location, time range and description text.
    Each frame includes its stored telemetry match."""
    return _frames(queries, mission_id, paging, times, location, search)


@router.get("/missions/{mission_id}/frames/search", response_model=FramePage,
            summary="Search frame descriptions", responses=errors(404, 422, 503))
def search_frames(mission_id: MissionIdPath, queries: QueriesDep,
                  q: Annotated[str, Query(min_length=1, max_length=200, description=TEXT_HELP)],
                  paging: Annotated[PageParams, Depends(page_params)],
                  times: Annotated[TimeRange, Depends(time_range)],
                  location: LocationQuery = None) -> FramePage:
    """Same query as `GET /missions/{mission_id}/frames?search=...`, with the text required."""
    return _frames(queries, mission_id, paging, times, location, q)


@router.get("/frames/{frame_id}", response_model=FrameResponse, summary="Get a frame",
            responses=errors(404, 422, 503))
def get_frame(request: Request, frame_id: FrameIdPath, queries: QueriesDep) -> FrameResponse:
    """One frame with its stored telemetry match (and the matched telemetry record, if any)."""
    view = queries.get_frame(frame_id)
    if view is None:
        raise ApiError(404, "FRAME_NOT_FOUND", f"Frame {frame_id} does not exist.")
    check_record(request, view.frame.mission_id)
    return FrameResponse.from_view(view)
