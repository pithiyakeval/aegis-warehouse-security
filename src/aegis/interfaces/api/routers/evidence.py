"""Evidence: the derived mission event timeline, frame evidence, and the evidence-ID resolver."""
from __future__ import annotations

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Query

from aegis.domain.evidence import EventKind, EventQuery
from aegis.domain.values import SiteTime
from aegis.interfaces.api.dependencies import EvidenceDep
from aegis.interfaces.api.errors import ApiError
from aegis.interfaces.api.schemas.common import (
    SITE_TIME,
    EvidenceIdPath,
    FrameIdPath,
    MissionIdPath,
    PageParams,
    errors,
    page_meta,
    page_params,
)
from aegis.interfaces.api.schemas.evidence import (
    EventPage,
    EventResponse,
    EvidenceItemResponse,
    FrameEvidenceResponse,
)

router = APIRouter(tags=["Evidence"])


def event_query(
    kind: Annotated[list[EventKind] | None, Query(description="Only these event kinds (repeatable).")] = None,
    start_time: Annotated[SiteTime | None, Query(description=f"Inclusive lower bound. {SITE_TIME}")] = None,
    end_time: Annotated[SiteTime | None, Query(description=f"EXCLUSIVE upper bound. {SITE_TIME}")] = None,
) -> EventQuery:
    start: datetime | None = start_time
    end: datetime | None = end_time
    if start and end and end <= start:
        raise ApiError(422, "INVALID_TIME_RANGE", "end_time must be after start_time.")
    return EventQuery(kinds=frozenset(kind) if kind else None, start=start, end=end)


@router.get("/missions/{mission_id}/events", response_model=EventPage, summary="Mission event timeline",
            responses=errors(404, 422, 503))
def mission_events(mission_id: MissionIdPath, evidence: EvidenceDep,
                   paging: Annotated[PageParams, Depends(page_params)],
                   query: Annotated[EventQuery, Depends(event_query)]) -> EventPage:
    """The mission's events in causal order: start, frames, detections, rule hits, incidents opened and
    closed, notifications, the end, then human review actions. Derived from stored records on every request
    (never stored itself); each event cites the evidence IDs it comes from. A time filter matches
    site-local event times, so REVIEW_ACTION events (system time only) are left out when one is given."""
    page = evidence.events(mission_id, query, limit=paging.page_size, offset=paging.offset)
    return EventPage(items=[EventResponse.of(e) for e in page.items], pagination=page_meta(paging, page))


@router.get("/frames/{frame_id}/evidence", response_model=FrameEvidenceResponse, summary="Frame evidence",
            responses=errors(404, 422, 503))
def frame_evidence(frame_id: FrameIdPath, evidence: EvidenceDep) -> FrameEvidenceResponse:
    """Everything stored about one frame: its telemetry link and telemetry, the detections the analysis read
    from its text, the rule hits it produced with their basis, their incidents and notifications."""
    return FrameEvidenceResponse.of(evidence.frame_evidence(frame_id))


@router.get("/evidence/{evidence_id}", response_model=EvidenceItemResponse, summary="Resolve an evidence ID",
            responses=errors(404, 409, 422, 503))
def resolve_evidence(evidence_id: EvidenceIdPath, evidence: EvidenceDep) -> EvidenceItemResponse:
    """The stored record an evidence ID names, never a guess. **404** `EVIDENCE_NOT_FOUND` when nothing
    stored has the ID; **404** `SESSION_SCOPED_EVIDENCE` for dashboard-session IDs (`OBS-n`, `INC-n`), which
    are never persisted; **409** `AMBIGUOUS_EVIDENCE_ID` when the ID names more than one stored record
    (`details.candidates` lists them)."""
    return EvidenceItemResponse.of(evidence.resolve(evidence_id))
