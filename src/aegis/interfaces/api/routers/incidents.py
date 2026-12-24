"""Stored mission incidents: list, dossier and (read-only) human review."""
from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request

from aegis.application.evidence import DEFAULT_DOSSIER_FRAMES, MAX_DOSSIER_FRAMES
from aegis.domain.incidents.records import IncidentAutoStatus
from aegis.domain.incidents.review import ReviewStatus
from aegis.domain.security_rules.entities import Level
from aegis.interfaces.api.dependencies import EvidenceDep
from aegis.interfaces.api.identity import check_record, scope
from aegis.interfaces.api.schemas.common import (
    IncidentIdPath,
    MissionIdPath,
    PageParams,
    errors,
    page_meta,
    page_params,
)
from aegis.interfaces.api.schemas.evidence import (
    FleetIncidentPage,
    IncidentDossierResponse,
    IncidentListItem,
    IncidentPage,
    LevelName,
    ReviewResponse,
)

router = APIRouter(tags=["Incidents"])


@router.get("/missions/{mission_id}/incidents", response_model=IncidentPage, summary="List mission incidents",
            responses=errors(404, 422, 503))
def list_incidents(
    mission_id: MissionIdPath, evidence: EvidenceDep, paging: Annotated[PageParams, Depends(page_params)],
    min_level: Annotated[LevelName | None,
                         Query(description="Only incidents at this level or higher.")] = None,
    auto_status: Annotated[IncidentAutoStatus | None,
                           Query(description="OPEN or CLOSED, as set by the analysis (not the human "
                                             "review status).")] = None,
) -> IncidentPage:
    """Incidents of the mission's stored analysis, in the order they were opened, each with its human review
    status. An empty list when the mission has not been analysed."""
    page = evidence.list_incidents(mission_id, min_level=Level[min_level] if min_level else None,
                                   auto_status=auto_status, limit=paging.page_size, offset=paging.offset)
    return IncidentPage(items=[IncidentListItem.of_summary(s) for s in page.items],
                        pagination=page_meta(paging, page))


@router.get("/incidents", response_model=FleetIncidentPage, summary="List incidents of every mission",
            responses=errors(422, 503))
def list_fleet_incidents(
    request: Request,
    evidence: EvidenceDep, paging: Annotated[PageParams, Depends(page_params)],
    min_level: Annotated[LevelName | None,
                         Query(description="Only incidents at this level or higher.")] = None,
    auto_status: Annotated[IncidentAutoStatus | None,
                           Query(description="OPEN or CLOSED, as set by the analysis (not the human "
                                             "review status).")] = None,
    review_status: Annotated[ReviewStatus | None,
                             Query(description="Only incidents with this human review status (NEW when "
                                               "never reviewed).")] = None,
) -> FleetIncidentPage:
    """Incidents of every stored mission in one request: missions most recent first, each mission's
    incidents in the order they were opened, each with its human review status. Read-only. Missions
    that were never analysed contribute nothing. Same items as `/missions/{mission_id}/incidents`; the
    fleet is read in a bounded number of database statements, not one request per mission."""
    fleet = evidence.fleet_incidents(allowed=scope(request))
    floor = Level[min_level] if min_level else None
    matching = [s for row in fleet.missions for s in row.incidents
                if (floor is None or s.incident.level >= floor)
                and (auto_status is None or s.incident.auto_status == auto_status)
                and (review_status is None or s.review_status == review_status)]
    page = matching[paging.offset:paging.offset + paging.page_size]
    return FleetIncidentPage(items=[IncidentListItem.of_summary(s) for s in page],
                             pagination=paging.meta(len(matching)), mission_total=fleet.mission_total,
                             missions_read=len(fleet.missions), missions_truncated=fleet.truncated)


@router.get("/incidents/{incident_id}", response_model=IncidentDossierResponse, summary="Incident dossier",
            responses=errors(404, 422, 503))
def incident_dossier(
    request: Request,
    incident_id: IncidentIdPath, evidence: EvidenceDep,
    max_frames: Annotated[int, Query(ge=1, le=MAX_DOSSIER_FRAMES,
                                     description="Evidence frames to include, from the first.")]
    = DEFAULT_DOSSIER_FRAMES,
) -> IncidentDossierResponse:
    """The incident with all its stored evidence: rule hits and their basis, frames with detections and
    telemetry, notifications, the human review, provenance and limitations. `allowed_ids` lists exactly the
    evidence IDs it contains; `truncated` is true when frames were left out by `max_frames`."""
    if scope(request) is not None:
        check_record(request, evidence.incident_mission(incident_id))
    dossier = evidence.incident_dossier(incident_id, max_frames=max_frames)
    check_record(request, dossier.mission.mission_id)
    return IncidentDossierResponse.of(dossier)


@router.get("/incidents/{incident_id}/review", response_model=ReviewResponse, summary="Incident review",
            responses=errors(404, 422, 503))
def incident_review(request: Request, incident_id: IncidentIdPath, evidence: EvidenceDep) -> ReviewResponse:
    """The human review of a stored mission incident: status, assignee, notes and audit trail. Read-only:
    review changes are made in the dashboard; API writes wait for authentication."""
    if scope(request) is not None:
        check_record(request, evidence.incident_mission(incident_id))
    return ReviewResponse.of(evidence.incident_review(incident_id))
