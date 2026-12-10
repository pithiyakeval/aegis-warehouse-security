"""Stored mission security analysis: read it, or (localhost only) run it.

The analysis is the deterministic pipeline (keyword reader -> security rules -> incident
correlation) run over a finished, correlated mission's stored frames. No language model is
involved. The write route is a separate router so the app can leave it out entirely when the
API is not bound to a loopback address (decision D8).
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Response, status

from aegis.application.mission_analysis import AnalysisOutcome
from aegis.interfaces.api.dependencies import AnalysisDep, EvidenceDep, require_trusted_caller
from aegis.interfaces.api.errors import ApiError
from aegis.interfaces.api.schemas.common import MissionIdPath, errors
from aegis.interfaces.api.schemas.evidence import AnalysisRunResponse, MissionAnalysisResponse

router = APIRouter(tags=["Analysis"])
write_router = APIRouter(tags=["Analysis"])


def _stored(mission_id: str, evidence: EvidenceDep) -> MissionAnalysisResponse:
    summary = evidence.mission_evidence(mission_id)
    if summary.analysis is None:
        raise ApiError(404, "ANALYSIS_NOT_FOUND", f"Mission {mission_id} has not been analysed.")
    return MissionAnalysisResponse.of(summary, summary.analysis)


@router.get("/missions/{mission_id}/analysis", response_model=MissionAnalysisResponse,
            summary="Stored mission analysis", responses=errors(404, 422, 503))
def get_analysis(mission_id: MissionIdPath, evidence: EvidenceDep) -> MissionAnalysisResponse:
    """The stored security analysis of a mission: version, fingerprints, record counts, provenance and
    limitations. `ANALYSIS_NOT_FOUND` (404) when the mission exists but was never analysed;
    `MISSION_NOT_FOUND` (404) when the mission does not exist."""
    return _stored(mission_id, evidence)


@write_router.post("/missions/{mission_id}/analysis", response_model=AnalysisRunResponse,
                   status_code=status.HTTP_201_CREATED,
                   summary="Analyse a mission (operator key, or localhost only without authentication)",
                   dependencies=[Depends(require_trusted_caller)],
                   responses={200: {"model": AnalysisRunResponse,
                                    "description": "Already analysed with identical settings and evidence; "
                                                   "nothing was written."},
                              **errors(403, 404, 409, 422, 503)})
def run_analysis(mission_id: MissionIdPath, analysis: AnalysisDep, evidence: EvidenceDep,
                 response: Response) -> AnalysisRunResponse:
    """Runs the deterministic security analysis of a finished (COMPLETED or FAILED), correlated mission and
    stores the result. Idempotent: **201** when analysed now, **200** when the identical analysis is already
    stored. **409** `MISSION_NOT_READY` when the mission is still running or its correlation is missing or
    out of date, and `CONFLICTING_RECORD` when it was analysed with different settings or evidence (the
    stored analysis is kept; re-analysis is not supported). Nothing is written on any error.

    With authentication enabled (`AEGIS_API_KEY`): accepted only with the operator key (401/403).
    Without it: accepted only from the local machine (`LOCALHOST_ONLY`, 403), and present only when the
    API is bound to a loopback address."""
    result = analysis.analyse(mission_id)
    stored = _stored(mission_id, evidence)
    if result.outcome is AnalysisOutcome.UNCHANGED:
        response.status_code = status.HTTP_200_OK
    return AnalysisRunResponse(**stored.model_dump(), outcome=result.outcome)
