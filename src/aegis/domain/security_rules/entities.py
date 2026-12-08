"""Security-rule vocabulary: severity levels, tunable thresholds and rule hits."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import IntEnum


class Level(IntEnum):
    LOW = 1
    MEDIUM = 2
    HIGH = 3
    CRITICAL = 4


@dataclass
class RuleConfig:
    """All the numbers in one place, so thresholds are easy to tune."""
    night_start_hour: int = 22            # 10 PM
    night_end_hour: int = 5               # 5 AM
    restricted_at_night: tuple[str, ...] = ("Gate A", "Zone C")
    gates: tuple[str, ...] = ("Gate A", "Gate B")
    grain_zone: str = "Zone C"
    loiter_minutes: float = 5
    battery_low_pct: int = 20
    repeat_visit_from: int = 2


DEFAULT = RuleConfig()


@dataclass
class RuleHit:
    rule_id: int
    rule_name: str
    level: Level
    title: str                  # one line the owner reads: "Smoke detected at Zone C"
    reason: str                 # why the rule fired
    recommendation: str         # what to do
    timestamp: datetime
    location: str
    incident_key: str           # "what thing, where" - used to group into incidents
    frame_id: int | None = None   # evidence: the memory frame that triggered it
