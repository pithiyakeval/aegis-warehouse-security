"""Incident and notification records produced by incident correlation."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

from aegis.domain.security_rules.entities import Level, RuleHit


@dataclass
class Notification:
    """What the owner actually receives."""
    kind: str                     # NEW / ESCALATED / UPDATED
    incident_id: int
    timestamp: datetime
    level: Level
    title: str
    reason: str
    recommendation: str
    frame_id: int | None = None   # evidence: the frame that caused this notification
    # The exact rule hit this notification was written from (its title, reason and
    # recommendation). Provenance only: excluded from equality and repr.
    trigger: RuleHit | None = field(default=None, compare=False, repr=False)

    def headline(self) -> str:
        return f"[{self.level.name}] {self.title}"


@dataclass
class Incident:
    id: int
    key: str
    location: str
    level: Level
    title: str
    reason: str
    recommendation: str
    opened_at: datetime
    last_seen: datetime
    observations: int = 1                         # frames that contributed
    rules: set[int] = field(default_factory=set)       # rule ids that applied
    status: str = "open"                          # open / closed
    closed_at: datetime | None = None
    timeline: list[str] = field(default_factory=list)  # readable history
    evidence_frame_ids: list[int] = field(default_factory=list)  # memory frame ids, in order

    @property
    def duration_minutes(self) -> float:
        return (self.last_seen - self.opened_at).total_seconds() / 60
