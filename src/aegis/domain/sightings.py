"""Sightings: what memory knows about a detection, and the rules that decide it.

Key idea - a "visit": consecutive sightings of the same thing close together in
time are ONE visit. A gap longer than the visit gap starts a NEW visit. That is
how 4 frames of a person standing at the gate stay one presence, while a truck
at 09:00 and again at 14:00 become visit 1 and visit 2.

Visits vs. presence:
  - VISIT numbers are site-wide and per day ("blue truck, visit #2 today").
  - PRESENCE (and so dwell time) is per LOCATION and does not reset at midnight.
    A person at Gate A and then a person at Gate B ten minutes later are NOT one
    person standing at Gate B for ten minutes. Text observations cannot prove
    identity, so dwell only grows while the thing keeps being seen in one place.

These functions are pure: a repository looks up the previous sightings and asks
these functions what they mean.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from aegis.domain.observations import Detection


def entity_key(d: Detection) -> str:
    """What counts as 'the same thing': kind + label + colour (blue truck)."""
    return f"{d.object_type}:{d.label}:{d.colour or ''}"


@dataclass(frozen=True)
class PriorSighting:
    """The facts a policy needs about an earlier sighting."""
    timestamp: datetime
    visit_no: int
    visit_start: datetime


@dataclass(frozen=True)
class VisitDecision:
    visit_no: int
    visit_start: datetime
    is_new_visit: bool


def decide_visit(ts: datetime, previous_today: PriorSighting | None,
                 highest_visit_today: int, gap: timedelta) -> VisitDecision:
    """Continue the previous visit if it was seen within `gap`, else start a new one."""
    if previous_today is not None and ts - previous_today.timestamp <= gap:
        return VisitDecision(previous_today.visit_no, previous_today.visit_start, False)
    return VisitDecision(highest_visit_today + 1, ts, True)


def decide_presence_start(ts: datetime, previous_here: tuple[datetime, datetime] | None,
                          gap: timedelta) -> datetime:
    """Start of the unbroken run of sightings at this location.

    ``previous_here`` is (last seen here, its presence start) or None.
    """
    if previous_here is not None and ts - previous_here[0] <= gap:
        return previous_here[1]
    return ts


@dataclass
class Sighting:
    """What memory tells the rest of AEGIS about one detection."""
    detection: Detection
    timestamp: datetime
    location: str
    frame_id: int
    visit_no: int                 # 2 = second visit today
    is_new_visit: bool            # True the first frame of a visit
    visit_start: datetime         # when this (site-wide, per-day) visit began
    dwell_minutes: float          # how long it has been continuously present HERE
    previously_seen: datetime | None      # last time seen before this frame (any place)
    presence_start: datetime | None = None    # when continuous presence HERE began
