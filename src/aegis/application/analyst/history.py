"""Legacy role-only G4 proposal. This contract is not used by authenticated API routes.

The owner-scoped API uses interfaces/api/investigations.py and the separate
SQLite investigation_journal. The following describes the original proposal only.

The ask and resume routes record the answer they return, in the same request. A record is
model interpretation over stored evidence: it is kept apart, in its own table, and never copied
into incidents, reviews or evidence. ``asked_by`` is a role (``operator`` with authentication,
``local`` for a loopback-only API), never a key or its fingerprint.

Recording is best effort by design: an answer can take minutes of model time, so a failed write
(a busy database, a read-only database token) does not throw the answer away. The caller reports
``stored: false`` instead, and the failure is logged.
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Literal, Protocol

from pydantic import BaseModel, ConfigDict

from aegis.application.analyst.schemas import AgentResponse, Conversation, InvestigationStatus
from aegis.core.exceptions import StoredInvestigationNotFoundError

log = logging.getLogger(__name__)

AskedBy = Literal["operator", "local"]


class StoredInvestigation(BaseModel):
    """One stored investigation, without its answer: what a history list shows."""

    model_config = ConfigDict(frozen=True)

    investigation_id: str
    mission_id: str
    conversation_id: str
    question: str
    status: InvestigationStatus
    confidence_label: str
    model: str
    duration_ms: int
    asked_by: AskedBy
    resumed: bool
    answered_at: datetime  # UTC


class InvestigationRecord(BaseModel):
    """A stored investigation with the answer and conversation exactly as the API returned them."""

    model_config = ConfigDict(frozen=True)

    investigation: StoredInvestigation
    response: AgentResponse
    conversation: Conversation


class InvestigationRepository(Protocol):
    def now(self) -> datetime: ...

    def save(self, record: InvestigationRecord) -> None:
        """Insert, or replace the row of the same investigation (a resumed one)."""

    def get(self, investigation_id: str) -> InvestigationRecord | None: ...

    def list(
        self, *, mission_id: str | None, status: InvestigationStatus | None, limit: int, offset: int
    ) -> tuple[list[StoredInvestigation], int]:
        """Newest first, and the number of matches."""


class InvestigationHistory:
    def __init__(self, repository: InvestigationRepository) -> None:
        self._repository = repository

    def record(
        self, response: AgentResponse, conversation: Conversation, *, asked_by: AskedBy, resumed: bool
    ) -> bool:
        """Store an answer the API is about to return. True when it was stored."""
        summary = StoredInvestigation(
            investigation_id=response.investigation_id,
            mission_id=response.mission_id,
            conversation_id=conversation.conversation_id,
            question=response.question,
            status=response.status,
            confidence_label=response.confidence_label,
            model=response.model,
            duration_ms=response.duration_ms,
            asked_by=asked_by,
            resumed=resumed,
            answered_at=self._repository.now(),
        )
        try:
            self._repository.save(InvestigationRecord(investigation=summary, response=response,
                                                      conversation=conversation))
        except Exception as exc:  # the answer is returned all the same, marked as not stored
            log.error(
                "analyst investigation not stored",
                extra={
                    "investigation_id": response.investigation_id,
                    "mission_id": response.mission_id,
                    "error_type": type(exc).__name__,
                },
            )
            return False
        log.info(
            "analyst investigation stored",
            extra={"investigation_id": response.investigation_id, "mission_id": response.mission_id,
                   "status": response.status, "resumed": resumed},
        )
        return True

    def get(self, investigation_id: str) -> InvestigationRecord:
        record = self._repository.get(investigation_id)
        if record is None:
            raise StoredInvestigationNotFoundError(
                f"No stored investigation {investigation_id}. Only answers returned since stored "
                "investigations were introduced are kept."
            )
        return record

    def list(
        self, *, mission_id: str | None = None, status: InvestigationStatus | None = None,
        limit: int = 20, offset: int = 0,
    ) -> tuple[list[StoredInvestigation], int]:
        return self._repository.list(mission_id=mission_id, status=status, limit=limit, offset=offset)
