"""Stored mission incidents: list, dossier and (read-only) human review."""
from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query

from aegis.application.evidence import DEFAULT_DOSSIER_FRAMES, MAX_DOSSIER_FRAMES
from aegis.domain.incidents.records import IncidentAutoStatus
from aegis.domain.security_rules.entities import Level
from aegis.interfaces.api.dependencies import EvidenceDep
from aegis.interfaces.api.schemas.common import (
    IncidentIdPath,
    MissionIdPath,
    PageParams,
    errors,
    page_meta,
    page_params,
)
from aegis.interfaces.api.schemas.evidence import (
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


@router.get("/incidents/{incident_id}", response_model=IncidentDossierResponse, summary="Incident dossier",
            responses=errors(404, 422, 503))
def incident_dossier(
    incident_id: IncidentIdPath, evidence: EvidenceDep,
    max_frames: Annotated[int, Query(ge=1, le=MAX_DOSSIER_FRAMES,
                                     description="Evidence frames to include, from the first.")]
    = DEFAULT_DOSSIER_FRAMES,
) -> IncidentDossierResponse:
    """The incident with all its stored evidence: rule hits and their basis, frames with detections and
    telemetry, notifications, the human review, provenance and limitations. `allowed_ids` lists exactly the
    evidence IDs it contains; `truncated` is true when frames were left out by `max_frames`."""
    return IncidentDossierResponse.of(evidence.incident_dossier(incident_id, max_frames=max_frames))


@router.get("/incidents/{incident_id}/review", response_model=ReviewResponse, summary="Incident review",
            responses=errors(404, 422, 503))
def incident_review(incident_id: IncidentIdPath, evidence: EvidenceDep) -> ReviewResponse:
    """The human review of a stored mission incident: status, assignee, notes and audit trail. Read-only:
    review changes are made in the dashboard; API writes wait for authentication."""
    return ReviewResponse.of(evidence.incident_review(incident_id))
