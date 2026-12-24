"""Evidence: the registry, the derived mission event timeline, frame evidence and the evidence-ID resolver."""
from __future__ import annotations

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request

from aegis.domain.evidence import EventKind, EventQuery, EvidenceKind, EvidenceQuery
from aegis.domain.values import IDENTIFIER_PATTERN, SiteTime
from aegis.interfaces.api.dependencies import EvidenceDep
from aegis.interfaces.api.errors import ApiError
from aegis.interfaces.api.identity import check_record, forbid, scope
from aegis.interfaces.api.schemas.common import (
    SITE_TIME,
    EvidenceIdPath,
    FrameIdPath,
    MissionIdPath,
    PageParams,
    TimeRange,
    errors,
    page_meta,
    page_params,
    time_range,
)
from aegis.interfaces.api.schemas.evidence import (
    EventPage,
    EventResponse,
    EvidenceEntryResponse,
    EvidenceItemResponse,
    EvidencePage,
    FrameEvidenceResponse,
    PersistedKindName,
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
def frame_evidence(request: Request, frame_id: FrameIdPath, evidence: EvidenceDep) -> FrameEvidenceResponse:
    """Everything stored about one frame: its telemetry link and telemetry, the detections the analysis read
    from its text, the rule hits it produced with their basis, their incidents and notifications."""
    frame = evidence.frame_evidence(frame_id)
    check_record(request, frame.record.frame.mission_id)
    return FrameEvidenceResponse.of(frame)


@router.get("/evidence/{evidence_id}", response_model=EvidenceItemResponse, summary="Resolve an evidence ID",
            responses=errors(404, 409, 422, 503))
def resolve_evidence(request: Request, evidence_id: EvidenceIdPath,
                     evidence: EvidenceDep) -> EvidenceItemResponse:
    """The stored record an evidence ID names, never a guess. **404** `EVIDENCE_NOT_FOUND` when nothing
    stored has the ID; **404** `SESSION_SCOPED_EVIDENCE` for dashboard-session IDs (`OBS-n`, `INC-n`), which
    are never persisted; **409** `AMBIGUOUS_EVIDENCE_ID` when the ID names more than one stored record
    (`details.candidates` lists them)."""
    item = evidence.resolve(evidence_id)
    check_record(request, item.mission_id)
    return EvidenceItemResponse.of(item)


@router.get("/evidence", response_model=EvidencePage, summary="List stored evidence",
            responses=errors(404, 422, 503))
def list_evidence(
    request: Request,
    evidence: EvidenceDep,
    paging: Annotated[PageParams, Depends(page_params)],
    times: Annotated[TimeRange, Depends(time_range)],
    kind: Annotated[list[PersistedKindName] | None,
                    Query(description="Only these evidence kinds (repeatable).")] = None,
    mission_id: Annotated[str | None, Query(pattern=IDENTIFIER_PATTERN, max_length=64,
                                            description="Only this mission's evidence. **404** "
                                                        "`MISSION_NOT_FOUND` if it is not stored.")] = None,
    q: Annotated[str | None, Query(min_length=1, max_length=200,
                                   description="Case-insensitive substring of the evidence ID or of the "
                                               "record's own stored text. Plain-text match, not semantic "
                                               "search.")] = None,
    location: Annotated[str | None, Query(min_length=1, max_length=64,
                                          description="Exact location named by the record.")] = None,
) -> EvidencePage:
    """Every stored, citable record (missions, frames, telemetry, detections, rule hits, incidents,
    notifications and review actions on mission incidents), most recent site-local time first; review
    actions, which have only a system time, come last. A time bound matches the site-local `occurred_at`
    and therefore leaves review actions out. Each item says which stored fingerprint, if any, covers it;
    a recorded fingerprint is not a verification. Session IDs are never listed. Read-only."""
    allowed = scope(request)
    if allowed is not None and mission_id is not None and mission_id not in allowed:
        forbid()
    query = EvidenceQuery(allowed_missions=allowed,
                          kinds=frozenset(EvidenceKind(k) for k in kind) if kind else None,
                          mission_id=mission_id, text=q, location=location, start=times.start, end=times.end)
    page = evidence.list_evidence(query, limit=paging.page_size, offset=paging.offset)
    return EvidencePage(items=[EvidenceEntryResponse.of(e) for e in page.items],
                        pagination=page_meta(paging, page))
