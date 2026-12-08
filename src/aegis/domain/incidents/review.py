"""Human incident review: the status an operator gives an incident, notes and the audit trail.

This is separate from the AUTOMATIC ``Incident.status`` (open/closed), which the
incident manager sets when a situation goes quiet. Review status records what a
person decided; nothing automatic (rules, copilot, a future LLM) changes it.

Incidents are rebuilt from observations, so their numeric ``id`` is a per-run
counter. Reviews are keyed by ``incident_reference``, built from what the incident
IS (its correlation key and opening time), so replaying the same observations
finds the same reviews again.
"""
from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from aegis.core.exceptions import InvalidStateTransitionError
from aegis.domain.incidents.entities import Incident

MAX_NOTE_CHARS = 2000
MAX_NAME_CHARS = 80

NoteText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_NOTE_CHARS)]
PersonName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_NAME_CHARS)]


class ReviewStatus(StrEnum):
    NEW = "NEW"                        # nobody has looked at it yet
    ACKNOWLEDGED = "ACKNOWLEDGED"      # seen by an operator
    INVESTIGATING = "INVESTIGATING"    # someone is checking it
    RESOLVED = "RESOLVED"              # handled
    FALSE_ALARM = "FALSE_ALARM"        # checked, nothing wrong


ALLOWED_REVIEW_TRANSITIONS: dict[ReviewStatus, frozenset[ReviewStatus]] = {
    ReviewStatus.NEW: frozenset({ReviewStatus.ACKNOWLEDGED, ReviewStatus.INVESTIGATING,
                                 ReviewStatus.FALSE_ALARM}),
    ReviewStatus.ACKNOWLEDGED: frozenset({ReviewStatus.INVESTIGATING, ReviewStatus.RESOLVED,
                                          ReviewStatus.FALSE_ALARM}),
    ReviewStatus.INVESTIGATING: frozenset({ReviewStatus.RESOLVED, ReviewStatus.FALSE_ALARM}),
    # Reopening is allowed, but only back into an investigation (never silently to NEW).
    ReviewStatus.RESOLVED: frozenset({ReviewStatus.INVESTIGATING}),
    ReviewStatus.FALSE_ALARM: frozenset({ReviewStatus.INVESTIGATING}),
}


def allowed_next(status: ReviewStatus) -> tuple[ReviewStatus, ...]:
    """The statuses an operator may move to from `status`, in a stable order."""
    return tuple(s for s in ReviewStatus if s in ALLOWED_REVIEW_TRANSITIONS[status])


def check_review_transition(reference: str, current: ReviewStatus, target: ReviewStatus) -> None:
    if target not in ALLOWED_REVIEW_TRANSITIONS[current]:
        raise InvalidStateTransitionError(f"Incident {reference}", current.value, target.value)


def incident_reference(incident: Incident) -> str:
    """Stable identity of an incident: what it is about and when it opened."""
    return f"{incident.key}@{incident.opened_at.isoformat(timespec='seconds')}"


class AuditAction(StrEnum):
    STATUS_CHANGED = "STATUS_CHANGED"
    ASSIGNED = "ASSIGNED"
    NOTE_ADDED = "NOTE_ADDED"


class IncidentReview(BaseModel):
    """The current human review state of one incident."""

    model_config = ConfigDict(frozen=True)

    incident_reference: str
    status: ReviewStatus = ReviewStatus.NEW
    assignee: str | None = None
    version: int = Field(default=0, ge=0)        # optimistic concurrency: bumped on every change
    updated_at: datetime | None = None           # system time (UTC); None = never reviewed


class ReviewNote(BaseModel):
    model_config = ConfigDict(frozen=True)

    incident_reference: str
    author: PersonName
    text: NoteText
    created_at: datetime                          # system time (UTC)


class AuditEvent(BaseModel):
    """One persisted operator action. Never edited or deleted."""

    model_config = ConfigDict(frozen=True)

    incident_reference: str
    action: AuditAction
    actor: PersonName
    detail: str
    from_status: ReviewStatus | None = None
    to_status: ReviewStatus | None = None
    created_at: datetime                          # system time (UTC)
