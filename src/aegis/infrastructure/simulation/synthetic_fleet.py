"""The SIMULATED synthetic fleet: twelve generated patrol missions, AEGIS-SYN-001..012.

SIMULATED DATA. Hand-written frame descriptions and generated telemetry; no drone,
camera or video file is involved. Coordinates are synthetic (the same made-up site as
AEGIS-DEMO-001, its four zones only). Everything is built from fixed constants, so
every build produces identical records and identical IDs.

Marking. Every mission is ``simulated=True``, its name ends in "(simulated)", and the
mission, every frame and every telemetry record carry ``data_origin=simulated`` plus
the seed batch, so a seeded record can always be told apart from real data and from
the other simulated missions (AEGIS-DEMO-001, AEGIS-SCRIPTED-DAY).

This module only BUILDS domain objects. Storing them goes through the existing
mission ingestion (create, start, frames, telemetry, complete/fail, correlate) and
incidents only ever come from the existing mission analysis: nothing here creates a
rule hit, an incident, a review or an audit record.

Shape of a mission:
  - telemetry every 60 s (sequence = minute + 1, so a link dropout leaves a gap);
  - about one frame a minute, a few seconds after the telemetry tick (within the
    10 s correlation tolerance: EXACT at 0 s, APPROXIMATE otherwise); some minutes
    are unsampled, as with real video sampling;
  - the drone follows a fixed route (Gate A, Gate B, Zone C, Zone D; three minutes
    each), except where a scripted event puts it over a zone;
  - deliberate imperfections: GPS-degraded windows (no position or heading), link
    dropouts (no telemetry at all, so frames there correlate as MISSING), one
    location conflict, and one FAILED mission whose telemetry link is lost.

Which rules each mission is DESIGNED to exercise is recorded in ``expected_rules``;
the actual hits and incidents are whatever the deterministic analysis derives.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from aegis.domain.telemetry import TelemetryRecord
from aegis.domain.video import MissionRecording, VideoFrame, VideoMission

SYNTHETIC_PREFIX = "AEGIS-SYN-"
SEED_BATCH = "SYN-2026-12"
SCENARIO = "synthetic-fleet-v1"
PROPERTY_ID = "demo-warehouse"
FPS = 30
TELEMETRY_INTERVAL = timedelta(seconds=60)
ROUTE: tuple[str, ...] = ("Gate A", "Gate B", "Zone C", "Zone D")
ROUTE_LEG_MINUTES = 3
NOTE = "Generated demonstration data; no live drone, camera or video stream."

# Synthetic zone centres (not a real site); the same values as the demo mission.
ZONE_CENTRE: dict[str, tuple[float, float]] = {
    "Gate A": (18.530100, 73.850200),
    "Gate B": (18.530600, 73.851100),
    "Zone C": (18.529600, 73.851300),
    "Zone D": (18.529200, 73.850100),
}
ZONE_HEADING = {"Gate A": 45.0, "Gate B": 120.0, "Zone C": 210.0, "Zone D": 300.0}

# Routine camera text per zone. None of it names an object the reader detects.
ROUTINE: dict[str, tuple[str, ...]] = {
    "Gate A": ("Main gate closed, approach road empty",
               "Main gate shut, entrance clear, nothing unusual",
               "Main gate locked, access road quiet"),
    "Gate B": ("Gate B barrier down, lane clear",
               "Gate B barrier closed, nothing unusual",
               "Gate B lane empty, barrier secured"),
    "Zone C": ("Grain storage doors closed, nothing unusual",
               "Grain storage roof vents closed, area clear",
               "Grain storage loading bay shutters down, area quiet"),
    "Zone D": ("Boundary fence intact, nothing unusual",
               "Boundary fence line clear, gate in the fence locked",
               "Boundary lights on, fence intact"),
}

# Seconds after the telemetry tick at which the frame of that minute was sampled.
FRAME_OFFSETS = (0, 4, 7, 2, 9, 0, 3, 6, 0, 8, 1, 5)
UNSAMPLED_EVERY, UNSAMPLED_AT = 8, 5            # minute % 8 == 5 has no frame (unless an event)

Window = tuple[int, int]                          # inclusive minute range


@dataclass(frozen=True)
class Event:
    """What the camera shows at one minute of the mission, and where."""

    minute: int
    zone: str
    text: str


def span(first: int, last: int, zone: str, *texts: str) -> tuple[Event, ...]:
    """The same scene at every minute from `first` to `last`, cycling through `texts`."""
    return tuple(Event(m, zone, texts[(m - first) % len(texts)]) for m in range(first, last + 1))


@dataclass(frozen=True)
class MissionPlan:
    number: int
    name: str
    scenario: str
    drone: str
    start: datetime
    minutes: int
    battery_start: float
    battery_drain: float                           # percent per minute
    events: tuple[Event, ...]
    expected_rules: frozenset[int]
    gps_degraded: tuple[Window, ...] = ()
    link_dropout: tuple[Window, ...] = ()
    location_conflicts: tuple[tuple[int, str], ...] = ()   # (minute, zone the camera actually frames)
    failure_reason: str | None = None              # set: the mission FAILED at its end time
    telemetry_last_minute: int | None = None       # telemetry link lost after this minute
    frames_last_minute: int | None = None          # video lost after this minute
    _events: dict[int, Event] = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        by_minute: dict[int, Event] = {}
        for event in self.events:
            if event.minute in by_minute or not 0 <= event.minute <= self.minutes:
                raise ValueError(f"{self.mission_id}: bad or repeated event minute {event.minute}")
            if event.zone not in ZONE_CENTRE:
                raise ValueError(f"{self.mission_id}: unknown zone {event.zone}")
            by_minute[event.minute] = event
        object.__setattr__(self, "_events", by_minute)

    @property
    def mission_id(self) -> str:
        return f"{SYNTHETIC_PREFIX}{self.number:03d}"

    @property
    def ended_at(self) -> datetime:
        return self.start + timedelta(minutes=self.minutes)

    @property
    def failed(self) -> bool:
        return self.failure_reason is not None

    def event_at(self, minute: int) -> Event | None:
        return self._events.get(minute)

    def drone_zone(self, minute: int) -> str:
        """Where telemetry reports the drone: over the event's zone, else on its route."""
        event = self.event_at(minute)
        if event is not None:
            return event.zone
        return ROUTE[(minute // ROUTE_LEG_MINUTES + self.number) % len(ROUTE)]


def _night(day: int, hh: int, mm: int, month: int = 11) -> datetime:
    return datetime(2026, month, day, hh, mm)


PERSON_GATE_A = "A person standing at the main gate"
PERSON_ZONE_C = ("An unidentified person near the grain storage doors",
                 "A person crouching beside the grain storage doors")

PLANS: tuple[MissionPlan, ...] = (
    MissionPlan(
        1, "Night perimeter patrol - routine (simulated)", "routine-night", "syn-drone-01",
        _night(24, 22, 5), 25, 96.0, 0.8,
        events=(Event(11, "Gate B", "Security guard on foot patrol at Gate B, carrying a torch"),),
        expected_rules=frozenset()),
    MissionPlan(
        2, "Night patrol - unknown van returns (simulated)", "unknown-vehicle-repeat", "syn-drone-02",
        _night(25, 0, 40), 45, 97.0, 0.8,
        events=(
            Event(3, "Gate A", "An unknown white van parked near the main gate with headlights off"),
            Event(4, "Gate A", "The unknown white van still parked near the main gate"),
            Event(5, "Gate A", "Unknown white van near the main gate, engine running"),
            *span(12, 13, "Gate B", "An unidentified grey pickup idling outside Gate B"),
            *span(20, 21, "Zone C", *PERSON_ZONE_C),
            Event(27, "Gate A", PERSON_GATE_A),
            *span(40, 41, "Gate A", "The unknown white van is back near the main gate"),
        ),
        expected_rules=frozenset({2, 3, 7})),
    MissionPlan(
        3, "Daytime patrol - smoke at the boundary (simulated)", "boundary-smoke", "syn-drone-03",
        _night(26, 10, 15), 30, 98.0, 0.7,
        events=(
            *span(4, 6, "Zone D", "Smoke rising from dry grass beside the boundary fence"),
            Event(7, "Zone D", "Flames spreading through the dry grass beside the boundary fence"),
            Event(14, "Zone C", "A stray dog inside the grain storage area"),
            Event(20, "Gate B", "A delivery truck waiting at Gate B"),
            Event(27, "Zone C", "A dog sniffing at grain sacks near the storage doors"),
        ),
        expected_rules=frozenset({1, 5})),
    MissionPlan(
        4, "Night patrol - intrusion at grain storage (simulated)", "grain-intrusion", "syn-drone-01",
        _night(27, 1, 10), 35, 48.0, 0.9,
        events=(
            *span(5, 6, "Zone C", *PERSON_ZONE_C),
            Event(12, "Gate A", "Two people walking along the inside of the main gate"),
            Event(18, "Gate B", "An unfamiliar car stopped outside Gate B with lights off"),
            *span(24, 25, "Zone C", *PERSON_ZONE_C),
        ),
        expected_rules=frozenset({2, 3, 6})),
    MissionPlan(
        5, "Daytime logistics patrol - repeat deliveries (simulated)", "repeat-deliveries",
        "syn-drone-02", _night(28, 8, 30), 50, 99.0, 0.6,
        events=(
            *span(2, 3, "Gate B", "A blue truck waiting at Gate B for unloading"),
            Event(4, "Gate A", "A red truck parked at the main gate"),
            *span(10, 16, "Gate A", "A person standing beside the main gate",
                  "A person still waiting beside the main gate"),
            Event(20, "Zone C", "A cow wandering inside the grain storage yard"),
            Event(34, "Zone C", "A goat inside the grain storage near the sacks"),
            Event(40, "Gate B", "The blue truck is back at Gate B"),
            Event(44, "Gate A", "The red truck has returned to the main gate"),
        ),
        expected_rules=frozenset({4, 5, 7})),
    MissionPlan(
        6, "Night patrol - low battery return (simulated)", "low-battery", "syn-drone-03",
        _night(29, 2, 5), 35, 35.0, 0.6,
        events=(
            Event(6, "Zone D", "An unknown motorcycle stopped beside the boundary fence"),
            *span(12, 13, "Gate A", PERSON_GATE_A),
            *span(19, 20, "Zone C", "An unidentified individual near the grain storage doors"),
            Event(23, "Gate B", "A suspicious van parked outside Gate B, number plate covered"),
        ),
        expected_rules=frozenset({2, 3, 6}),
        gps_degraded=((15, 16),)),
    MissionPlan(
        7, "Night patrol - telemetry link lost (simulated)", "link-lost-failed", "syn-drone-01",
        _night(30, 23, 5), 22, 90.0, 0.8,
        events=(
            Event(4, "Gate A", PERSON_GATE_A),
            Event(9, "Gate A", "An unknown black car parked near the main gate"),
            *span(15, 18, "Zone D", "Image breaking up, boundary fence partly visible"),
        ),
        expected_rules=frozenset({2, 3}),
        failure_reason=("Telemetry link lost after 23:19; the drone returned on failsafe and the "
                        "mission was aborted (simulated)."),
        telemetry_last_minute=14, frames_last_minute=18),
    MissionPlan(
        8, "Afternoon patrol - loitering at the gates (simulated)", "gate-loitering", "syn-drone-02",
        _night(1, 14, 20, month=12), 30, 45.0, 0.9,
        events=(
            *span(3, 9, "Gate B", "A person standing beside the Gate B barrier",
                  "A person still standing at the Gate B barrier"),
            *span(15, 21, "Gate A", "A person waiting outside the main gate",
                  "A person still waiting outside the main gate"),
            Event(24, "Zone C", "A monkey on the grain storage roof"),
        ),
        expected_rules=frozenset({4, 5, 6})),
    MissionPlan(
        9, "Night patrol - gate climb attempt (simulated)", "gate-climb", "syn-drone-03",
        _night(2, 3, 0, month=12), 35, 92.0, 0.8,
        events=(
            Event(4, "Gate A", "A person climbing the main gate"),
            Event(5, "Gate A", "A person on top of the main gate"),
            Event(10, "Zone C", "An intruder moving between the grain storage doors"),
            Event(15, "Zone D", "An unidentified truck with lights off beside the boundary fence"),
            Event(21, "Gate B", "An unknown white car stopped at Gate B"),
            Event(28, "Gate A", "A person crouching beside the main gate"),
        ),
        expected_rules=frozenset({2, 3, 4})),
    MissionPlan(
        10, "Midday patrol - grain storage fire (simulated)", "grain-fire", "syn-drone-01",
        _night(3, 12, 10, month=12), 35, 97.0, 0.7,
        events=(
            Event(3, "Zone D", "Light smoke drifting over the boundary fence"),
            *span(10, 11, "Zone C", "Smoke coming from the grain storage roof vents"),
            *span(12, 13, "Zone C", "Fire visible inside the grain storage, smoke spreading"),
            *span(20, 26, "Gate B", "A worker standing at the Gate B barrier",
                  "A worker still standing at the Gate B barrier"),
            Event(30, "Zone C", "A cat inside the grain storage near the doors"),
        ),
        expected_rules=frozenset({1, 4, 5})),
    MissionPlan(
        11, "Night patrol - degraded GPS, several intrusions (simulated)", "degraded-gps-intrusions",
        "syn-drone-02", _night(4, 22, 10, month=12), 35, 50.0, 0.9,
        events=(
            Event(3, "Gate B", "An unknown van waiting outside Gate B, engine running"),
            *span(9, 10, "Zone C", "A person near the grain storage doors"),
            Event(16, "Gate A", "A person walking along the inside of the main gate"),
            Event(22, "Gate A", "An unidentified silver car stopped at the main gate"),
            Event(28, "Zone D", "A strange tractor parked beside the boundary fence"),
        ),
        expected_rules=frozenset({2, 3, 6}),
        gps_degraded=((8, 12),), link_dropout=((30, 31),)),
    MissionPlan(
        12, "Afternoon patrol - quiet, negative reports (simulated)", "negative-reports", "syn-drone-03",
        _night(5, 16, 0, month=12), 20, 96.0, 0.8,
        events=(
            Event(2, "Gate A", "No person at the main gate, barrier closed"),
            Event(6, "Zone C", "Grain storage clear, no animal inside"),
            Event(8, "Zone C", "A worker sweeping beside the grain storage doors"),
            Event(10, "Zone D", "Boundary checked, no smoke and no fire seen"),
            Event(14, "Gate B", "Gate B lane clear, no vehicle waiting"),
        ),
        expected_rules=frozenset(),
        location_conflicts=((17, "Zone D"),)),
)

FLEET_IDS: tuple[str, ...] = tuple(p.mission_id for p in PLANS)


def _origin() -> dict[str, str | int | float | bool | None]:
    return {"data_origin": "simulated", "seed_batch": SEED_BATCH}


def _in(minute: int, windows: tuple[Window, ...]) -> bool:
    return any(first <= minute <= last for first, last in windows)


def plan_mission(plan: MissionPlan) -> VideoMission:
    return VideoMission(
        mission_id=plan.mission_id, mission_name=plan.name, source_id=f"{plan.drone}-cam-main",
        drone_id=plan.drone, property_id=PROPERTY_ID, simulated=True,
        metadata={**_origin(), "scenario": SCENARIO, "scenario_name": plan.scenario, "note": NOTE})


def frame_minutes(plan: MissionPlan) -> list[int]:
    """The minutes that have a frame: all sampled minutes, and every scripted event."""
    last = plan.minutes if plan.frames_last_minute is None else plan.frames_last_minute
    return [m for m in range(last + 1)
            if plan.event_at(m) is not None or m % UNSAMPLED_EVERY != UNSAMPLED_AT]


def plan_frames(plan: MissionPlan) -> list[VideoFrame]:
    conflicts = dict(plan.location_conflicts)
    frames = []
    for m in frame_minutes(plan):
        # The first and last minute are sampled on the tick, so the last frame is never
        # after the mission's end time.
        offset = 0 if m in (0, plan.minutes) else FRAME_OFFSETS[m % len(FRAME_OFFSETS)]
        at = plan.start + timedelta(minutes=m, seconds=offset)
        event = plan.event_at(m)
        zone = conflicts.get(m, plan.drone_zone(m))
        text = event.text if event is not None else ROUTINE[zone][(m + plan.number) % len(ROUTINE[zone])]
        frames.append(VideoFrame(
            mission_id=plan.mission_id, frame_number=int((at - plan.start).total_seconds()) * FPS + 1,
            timestamp=at, description=text, source_id=f"{plan.drone}-cam-main", location_id=zone,
            metadata=_origin()))
    return frames


def plan_telemetry(plan: MissionPlan) -> list[TelemetryRecord]:
    last = plan.minutes if plan.telemetry_last_minute is None else plan.telemetry_last_minute
    records = []
    for m in range(last + 1):
        if _in(m, plan.link_dropout):
            continue
        at = plan.start + timedelta(minutes=m)
        zone = plan.drone_zone(m)
        lat, lon = ZONE_CENTRE[zone]
        jitter = (((m + plan.number) * 7) % 5 - 2) * 0.00001        # deterministic hover drift
        no_gps = _in(m, plan.gps_degraded)
        on_ground = m in (0, plan.minutes)
        records.append(TelemetryRecord(
            mission_id=plan.mission_id, sequence=m + 1, drone_id=plan.drone, timestamp=at,
            latitude=None if no_gps else round(lat + jitter, 6),
            longitude=None if no_gps else round(lon - jitter, 6),
            altitude_m=12.0 if on_ground else 38.0 + (m % 4),
            heading_deg=None if no_gps else ZONE_HEADING[zone],
            speed_mps=0.0 if on_ground else 4.0 + (m % 3) * 0.5,
            battery_pct=round(plan.battery_start - plan.battery_drain * m, 2), location_id=zone,
            metadata={**_origin(), **({"gps": "degraded"} if no_gps else {})}))
    return records


def plan_recording(plan: MissionPlan) -> MissionRecording:
    """One mission, ready for the existing ingestion steps (see ``fleet_recordings``)."""
    return MissionRecording(mission=plan_mission(plan), started_at=plan.start, ended_at=plan.ended_at,
                            frames=plan_frames(plan), telemetry=plan_telemetry(plan))


def fleet_recordings() -> list[tuple[MissionPlan, MissionRecording]]:
    """The whole fleet, in mission order. A plan with ``failure_reason`` must be FAILED
    (``fail_mission``) rather than completed; every other mission is completed."""
    return [(plan, plan_recording(plan)) for plan in PLANS]


def fleet_fingerprint() -> str:
    """SHA-256 of every generated record: identical across runs and machines."""
    payload = []
    for plan, rec in fleet_recordings():
        payload.append({
            "mission": rec.mission.model_dump(mode="json"),
            "started_at": rec.started_at.isoformat(), "ended_at": rec.ended_at.isoformat(),
            "failure_reason": plan.failure_reason,
            "frames": [f.model_dump(mode="json") for f in rec.frames],
            "telemetry": [t.model_dump(mode="json") for t in rec.telemetry],
        })
    text = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()
