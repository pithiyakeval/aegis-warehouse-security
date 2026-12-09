"""Incident review use cases: human status changes, assignment and notes, each audited.

Every action is validated, then written together with its audit event in one
transaction. Nothing here is automatic: rules, the copilot and any future LLM
never call these methods. The actor name is self-declared (AEGIS has no user
accounts yet) and is recorded as given.

A review is keyed by its incident reference: a dashboard-session key, or the ID of
a stored mission incident (``<mission>-I<nnn>``). When an incident-ID check is
wired in, a reference shaped like a mission incident ID must name a stored
incident before it can be reviewed, so no review is written for an incident that
does not exist. Session keys are not affected.
"""
from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass

from pydantic import ValidationError

from aegis.application.ports import IncidentReviewRepository
from aegis.core.exceptions import EvidenceNotFoundError, InvalidInputError
from aegis.domain.evidence import EvidenceKind, candidate_refs
from aegis.domain.incidents.review import (
    MAX_NAME_CHARS,
    MAX_NOTE_CHARS,
    AuditAction,
    AuditEvent,
    IncidentReview,
    ReviewNote,
    ReviewStatus,
    check_review_transition,
)

log = logging.getLogger(__name__)


def _clean(value: str | None, what: str, max_chars: int) -> str:
    text = (value or "").strip()
    if not text:
        raise InvalidInputError(f"{what} is required.")
    if len(text) > max_chars:
        raise InvalidInputError(f"{what} must be at most {max_chars} characters (got {len(text)}).")
    return text


@dataclass(frozen=True)
class ReviewRecord:
    """Everything the review panel shows for one incident."""
    review: IncidentReview
    notes: tuple[ReviewNote, ...]
    audit: tuple[AuditEvent, ...]


class IncidentReviewService:
    def __init__(self, repository: IncidentReviewRepository,
                 incident_exists: Callable[[str], bool] | None = None) -> None:
        self._repo = repository
        self._incident_exists = incident_exists

    def _require_known(self, reference: str) -> None:
        """Refuse a review write for a mission-incident ID that is not stored."""
        if self._incident_exists is None:
            return
        incident_shaped = any(r.kind is EvidenceKind.INCIDENT for r in candidate_refs(reference))
        if incident_shaped and not self._incident_exists(reference):
            raise EvidenceNotFoundError(f"Incident {reference} does not exist; only stored incidents can be "
                                        "reviewed. Nothing was written.")

    def review_of(self, reference: str) -> IncidentReview:
        """The stored review, or a NEW (never reviewed) one."""
        return self._repo.get(reference) or IncidentReview(incident_reference=reference)

    def record(self, reference: str) -> ReviewRecord:
        return ReviewRecord(self.review_of(reference), tuple(self._repo.notes(reference)),
                            tuple(self._repo.audit_trail(reference)))

    def change_status(self, reference: str, target: ReviewStatus, actor: str,
                      reason: str = "") -> IncidentReview:
        actor = _clean(actor, "Operator name", MAX_NAME_CHARS)
        self._require_known(reference)
        current = self.review_of(reference)
        check_review_transition(reference, current.status, target)
        detail = f"{current.status.value} → {target.value}"
        if reason.strip():
            detail += f": {_clean(reason, 'Reason', MAX_NOTE_CHARS)}"
        audit = AuditEvent(incident_reference=reference, action=AuditAction.STATUS_CHANGED, actor=actor,
                           detail=detail, from_status=current.status, to_status=target,
                           created_at=self._repo.now())
        saved = self._repo.save(current.model_copy(update={"status": target}), current.version, audit)
        log.info("incident review status changed", extra={"incident": reference, "to": target.value})
        return saved

    def assign(self, reference: str, assignee: str, actor: str) -> IncidentReview:
        actor = _clean(actor, "Operator name", MAX_NAME_CHARS)
        assignee = _clean(assignee, "Assignee", MAX_NAME_CHARS)
        self._require_known(reference)
        current = self.review_of(reference)
        if current.assignee == assignee:
            raise InvalidInputError(f"The incident is already assigned to {assignee}.")
        audit = AuditEvent(incident_reference=reference, action=AuditAction.ASSIGNED, actor=actor,
                           detail=f"Assigned to {assignee}" + (f" (was {current.assignee})"
                                                              if current.assignee else ""),
                           created_at=self._repo.now())
        return self._repo.save(current.model_copy(update={"assignee": assignee}), current.version, audit)

    def add_note(self, reference: str, text: str, author: str) -> ReviewNote:
        author = _clean(author, "Operator name", MAX_NAME_CHARS)
        body = _clean(text, "Note", MAX_NOTE_CHARS)
        self._require_known(reference)
        now = self._repo.now()
        try:
            note = ReviewNote(incident_reference=reference, author=author, text=body, created_at=now)
        except ValidationError as exc:          # cleaned above; kept so a model change cannot slip through
            raise InvalidInputError(f"The note was rejected: {exc.errors()[0]['msg']}") from None
        preview = body if len(body) <= 80 else body[:77] + "..."
        self._repo.add_note(note, AuditEvent(incident_reference=reference, action=AuditAction.NOTE_ADDED,
                                             actor=author, detail=f"Note: {preview}", created_at=now))
        return note

    def recent_activity(self, limit: int = 20) -> list[AuditEvent]:
        return self._repo.recent_audit(limit)

    def status_counts(self) -> dict[ReviewStatus, int]:
        return self._repo.status_counts()
