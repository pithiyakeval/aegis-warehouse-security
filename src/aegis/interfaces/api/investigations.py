"""Request boundary for durable Analyst runs. Identity comes exclusively from middleware."""
from __future__ import annotations

import logging
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from fastapi import APIRouter, Depends, Header, Path, Query, Request, Response

from aegis.application.analyst.agent import InvestigationState
from aegis.application.analyst.recovery import PendingInvestigations
from aegis.application.analyst.schemas import AgentResponse, Conversation
from aegis.bootstrap.history import Jobs, Journal
from aegis.core.exceptions import InvestigationInterruptedError, InvestigationNotFoundError
from aegis.interfaces.api.dependencies import AnalystDep, require_trusted_caller
from aegis.interfaces.api.identity import forbid
from aegis.interfaces.api.schemas.analyst import AnalystAnswerResponse, AnalystQuestion, InvestigationSummary
from aegis.interfaces.api.schemas.common import MissionIdPath

log = logging.getLogger(__name__)
router = APIRouter(tags=["AI Analyst"], dependencies=[Depends(require_trusted_caller)])


class Run:
    def __init__(self, request: Request, mission: str) -> None:
        self.request = request
        self.mission = mission
        self.owner: str = request.state.user.subject
        self.db: Journal = request.app.state.journal
        self.pending: PendingInvestigations[InvestigationState] = request.state.pending
        self.token: str | None = None
        self.follow_up = False

    def prior(self, supplied: Conversation | None) -> Conversation | None:
        if supplied is None:
            return None
        prior = self.db.trusted(self.owner, self.mission, supplied)
        if prior is None:
            forbid()
        self.follow_up = True
        return prior

    def finish(self, answer: AgentResponse, turns: Conversation,
               pending: InvestigationState | None = None) -> AnalystAnswerResponse:
        if pending is None:
            pending = self.pending.take(answer.investigation_id, self.mission)
        recover = committed = False
        try:
            if answer.mission_id != self.mission or (answer.resumable and pending is None):
                raise ValueError("Invalid investigation")
            recover = self.db.save(self.owner, answer, turns, pending=pending,
                                   token=self.token, follow_up=self.follow_up)
            committed = True
        except Exception as exc:
            # A successful model response is still useful when a transaction fails.
            log.error("investigation save failed", extra={"investigation_id": answer.investigation_id,
                                                          "error_type": type(exc).__name__})
        return AnalystAnswerResponse(response=answer.model_copy(update={"resumable": recover}),
                                     conversation=turns, stored=committed and not self.db.session_only,
                                     session_only=committed and self.db.session_only)

    @contextmanager
    def execute(self, iid: str | None = None) -> Iterator[None]:
        if iid:
            claim = self.db.claim(self.owner, self.mission, iid)
            self.token = claim.token
            self.pending.save(iid, self.mission, claim.state)
        try:
            yield
        except InvestigationInterruptedError as exc:
            # The pending agent state includes the prior trusted turns, before this question.
            state = self.pending.take(exc.investigation_id, self.mission)
            exc.resumable = False
            self.request.state.stored = False
            if state and exc.partial:
                result = self.finish(AgentResponse.model_validate(exc.partial), state.conversation, state)
                self.request.state.stored = result.stored
                self.request.state.session_only = result.session_only
                exc.resumable = result.response.resumable
                exc.partial = result.response.model_dump(mode="json")
            raise
        except BaseException:
            if iid and self.token:
                try:
                    self.db.release(self.owner, self.mission, iid, self.token)
                except Exception:
                    log.warning("recovery lease will expire", extra={"investigation_id": iid})
            raise


@router.get("/missions/{mission_id}/analyst/investigations")
def recent(request: Request, mission_id: MissionIdPath, offset: int = Query(0, ge=0, le=1_000_000)
           ) -> list[InvestigationSummary]:
    """Up to 50 recent unexpired investigations for this operator and mission."""
    journal: Journal = request.app.state.journal
    rows = journal.recent(request.state.user.subject, mission_id, offset)
    return [InvestigationSummary.model_validate(row) for row in rows]


@router.get("/missions/{mission_id}/analyst/investigations/{investigation_id}")
def detail(request: Request, mission_id: MissionIdPath,
           investigation_id: str = Path(pattern="^[a-f0-9]{32}$")) -> AnalystAnswerResponse:
    """Return one owned response and its trusted conversation, never the recovery checkpoint."""
    journal: Journal = request.app.state.journal
    answer, turns = journal.get(request.state.user.subject, mission_id, investigation_id)
    return AnalystAnswerResponse(response=answer, conversation=turns, stored=not journal.session_only,
                                 session_only=journal.session_only)


@router.delete("/missions/{mission_id}/analyst/conversations/{conversation_id}", status_code=204)
def delete_thread(request: Request, mission_id: MissionIdPath,
                  conversation_id: str = Path(pattern="^[a-f0-9]{32}$")) -> Response:
    """Delete the entire owned conversation, including dependent answers and checkpoints."""
    journal: Journal = request.app.state.journal
    if not journal.delete(request.state.user.subject, mission_id, conversation_id):
        raise InvestigationNotFoundError("Conversation unavailable.")
    return Response(status_code=204)


@router.post("/missions/{mission_id}/analyst/jobs", status_code=202)
def enqueue(request: Request, mission_id: MissionIdPath, body: AnalystQuestion, analyst: AnalystDep,
            key: str = Header(alias="Idempotency-Key", pattern=r"^[A-Za-z0-9_-]{8,128}$")
            ) -> dict[str, Any]:
    """Queue a private investigation. Reuse the same key for retries of this request."""
    jobs = Jobs(request.app.state.journal)
    run = Run(request, mission_id)
    state = analyst.new_state(mission_id, body.question, run.prior(body.conversation))
    iid = jobs.submit(run.owner, state, key, run.follow_up)
    log.info("job submission", extra={"request_id": request.state.request_id, "investigation_id": iid})
    return jobs.status(run.owner, mission_id, iid)


@router.get("/missions/{mission_id}/analyst/jobs")
def outstanding(request: Request, mission_id: MissionIdPath) -> list[dict[str, Any]]:
    return Jobs(request.app.state.journal).outstanding(request.state.user.subject, mission_id)


@router.get("/missions/{mission_id}/analyst/jobs/{investigation_id}")
def job_status(request: Request, mission_id: MissionIdPath,
               investigation_id: str = Path(pattern="^[a-f0-9]{32}$")) -> dict[str, Any]:
    return Jobs(request.app.state.journal).describe(request.state.user.subject, mission_id, investigation_id)


@router.post("/missions/{mission_id}/analyst/jobs/{investigation_id}/cancel")
def cancel(request: Request, mission_id: MissionIdPath,
           investigation_id: str = Path(pattern="^[a-f0-9]{32}$")) -> dict[str, Any]:
    return Jobs(request.app.state.journal).status(request.state.user.subject, mission_id,
                                                 investigation_id, cancel=True)
