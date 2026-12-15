"""Session-only simulation review of stored incidents (UI-1).

Stored reviews are read only in this build. To let an operator walk through a review
(status change, assignee, note) without touching any stored record, Incident
Intelligence keeps a simulation review per incident in ``st.session_state``: plain
Python objects, never a database, gone when the browser session ends.

The same transition rules as the stored workflow apply (``check_review_transition``),
starting from the stored status, so the simulation is faithful without writing.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime

from aegis.core.exceptions import AegisError
from aegis.domain.incidents.review import (
    MAX_NAME_CHARS,
    MAX_NOTE_CHARS,
    ReviewStatus,
    allowed_next,
    check_review_transition,
)


class SessionReviewError(AegisError):
    """A simulation review step was refused (invalid transition or input)."""


@dataclass(frozen=True)
class SessionStep:
    at: datetime                       # system time (UTC)
    actor: str
    from_status: ReviewStatus
    to_status: ReviewStatus
    assignee: str | None
    note: str


@dataclass
class SessionReview:
    incident_id: str
    stored_status: ReviewStatus        # where the simulation started
    steps: list[SessionStep] = field(default_factory=list)

    @property
    def status(self) -> ReviewStatus:
        return self.steps[-1].to_status if self.steps else self.stored_status

    @property
    def assignee(self) -> str | None:
        return next((s.assignee for s in reversed(self.steps) if s.assignee), None)

    def choices(self) -> tuple[ReviewStatus, ...]:
        """The current status (to add a note or assign without a change) and its allowed next statuses."""
        return (self.status, *allowed_next(self.status))

    def record(self, actor: str, to_status: ReviewStatus, assignee: str = "", note: str = "",
               clock: datetime | None = None) -> SessionStep:
        actor, assignee, note = actor.strip(), assignee.strip(), note.strip()
        if not actor:
            raise SessionReviewError("Enter your name for the simulation review.")
        if len(actor) > MAX_NAME_CHARS or len(assignee) > MAX_NAME_CHARS:
            raise SessionReviewError(f"Names are limited to {MAX_NAME_CHARS} characters.")
        if len(note) > MAX_NOTE_CHARS:
            raise SessionReviewError(f"Notes are limited to {MAX_NOTE_CHARS} characters.")
        if to_status is not self.status:
            check_review_transition(self.incident_id, self.status, to_status)
        elif not note and not assignee:
            raise SessionReviewError("Choose a new status, an assignee or a note.")
        step = SessionStep(at=clock or datetime.now(UTC), actor=actor, from_status=self.status,
                           to_status=to_status, assignee=assignee or None, note=note)
        self.steps.append(step)
        return step
