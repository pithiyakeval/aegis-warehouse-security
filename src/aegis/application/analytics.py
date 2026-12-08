"""Security metrics derived from processed frames and incidents.

Only figures that can be calculated from stored data; nothing predictive.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from aegis.application.ingestion import FrameResult, SecurityPipeline
from aegis.domain.incidents.entities import Incident
from aegis.domain.security_rules.entities import Level


def frame_severity(frame: FrameResult) -> Level | None:
    """The most serious rule level raised by a frame (None for a quiet frame)."""
    return max((h.level for h in frame.hits), default=None)


def severity_of_frame_id(pipeline: SecurityPipeline, frame_id: int) -> Level | None:
    frame = pipeline.frame(frame_id)
    return frame_severity(frame) if frame else None


def severity_counts(incidents: list[Incident]) -> dict[Level, int]:
    """Incident count per level, every level present (zero included)."""
    return {level: sum(1 for i in incidents if i.level == level) for level in Level}


def highest_level(incidents: list[Incident]) -> Level | None:
    return max((i.level for i in incidents), default=None)


@dataclass(frozen=True)
class ZoneMetrics:
    location: str
    frames: int
    incidents: int
    open_incidents: int
    highest: Level | None
    last_seen: datetime | None


def zone_metrics(pipeline: SecurityPipeline, location: str) -> ZoneMetrics:
    frames = [f for f in pipeline.frames if f.parsed.location == location]
    incidents = [i for i in pipeline.incidents.incidents if i.location == location]
    return ZoneMetrics(
        location=location,
        frames=len(frames),
        incidents=len(incidents),
        open_incidents=sum(1 for i in incidents if i.status == "open"),
        highest=highest_level(incidents),
        last_seen=max((f.parsed.timestamp for f in frames), default=None),
    )


def incidents_by_hour(incidents: list[Incident]) -> list[tuple[datetime, Level, int]]:
    """(hour the incidents opened in, level, count), oldest hour first."""
    counts: dict[tuple[datetime, Level], int] = {}
    for i in incidents:
        hour = i.opened_at.replace(minute=0, second=0, microsecond=0)
        counts[(hour, i.level)] = counts.get((hour, i.level), 0) + 1
    return [(hour, level, n) for (hour, level), n in sorted(counts.items())]


def detection_counts(pipeline: SecurityPipeline) -> dict[str, int]:
    """Detections per object type across every processed observation (types never seen omitted)."""
    counts: dict[str, int] = {}
    for f in pipeline.frames:
        for d in f.parsed.detections:
            counts[d.object_type] = counts.get(d.object_type, 0) + 1
    return dict(sorted(counts.items(), key=lambda kv: (-kv[1], kv[0])))


def rule_hit_counts(pipeline: SecurityPipeline) -> dict[int, int]:
    """Rule id -> number of hits in the current run."""
    counts: dict[int, int] = {}
    for f in pipeline.frames:
        for h in f.hits:
            counts[h.rule_id] = counts.get(h.rule_id, 0) + 1
    return counts
