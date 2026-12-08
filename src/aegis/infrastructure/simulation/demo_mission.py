"""The simulated demo mission AEGIS-DEMO-001: a 24-minute night patrol.

SIMULATED DATA. Hand-written frame descriptions and generated telemetry; no drone,
camera or video file is involved. Coordinates are synthetic. Everything is built
from fixed constants, so every load produces identical records and identical IDs.

Video: a 30 fps recording sampled at irregular moments, so frame numbers are
``seconds_since_start * 30 + 1`` with gaps (dropped/unsampled frames are normal).
Telemetry: one record every 30 s, with deliberate imperfections:
  - 00:38:00-00:38:30  GPS degraded: no position or heading reported
  - 00:44:00-00:46:00  telemetry link dropout: no records at all
  - 00:48:55           the camera frames Zone D while telemetry still reports
                       Zone C (a location conflict, flagged, not resolved)
Battery drains 0.45 % per 30 s, from 40 % at take-off to 17.95 % at 00:54:30.

What the EXISTING deterministic rules would raise for these descriptions once
perception is connected (Stage 4) — no alert is created by loading this mission:
  rule 3  unknown vehicle after hours   00:37:07 Gate A ("An unknown white van")
  rule 2  person in restricted area     00:47:00 and 00:47:30 Zone C (night, restricted)
  rule 6  drone battery low (<20 %)     00:53:00 and 00:54:00
The people at Gate B and Zone C are separate sightings; nothing here says they are
the same individual.
"""
from __future__ import annotations

from datetime import datetime, timedelta

from aegis.domain.telemetry import TelemetryRecord
from aegis.domain.video import MissionRecording, VideoFrame, VideoMission

DEMO_MISSION_ID = "AEGIS-DEMO-001"
DRONE_ID = "drone-01"
SOURCE_ID = "drone-01-cam-main"
PROPERTY_ID = "demo-warehouse"
FPS = 30
TELEMETRY_INTERVAL = timedelta(seconds=30)

STARTED_AT = datetime(2026, 12, 8, 0, 30, 0)
ENDED_AT = datetime(2026, 12, 8, 0, 54, 30)

# Synthetic zone centres (not a real site).
ZONE_CENTRE: dict[str, tuple[float, float]] = {
    "Gate A": (18.530100, 73.850200),
    "Gate B": (18.530600, 73.851100),
    "Zone C": (18.529600, 73.851300),
    "Zone D": (18.529200, 73.850100),
}
ZONE_HEADING = {"Gate A": 45.0, "Gate B": 120.0, "Zone C": 210.0, "Zone D": 300.0}

# Where the drone flies: (from this time, zone it is over).
FLIGHT_PLAN: tuple[tuple[str, str], ...] = (
    ("00:30:00", "Gate A"), ("00:32:00", "Gate B"), ("00:33:30", "Zone C"), ("00:35:00", "Zone D"),
    ("00:36:30", "Gate A"), ("00:39:00", "Gate B"), ("00:42:30", "Gate A"), ("00:44:30", "Zone D"),
    ("00:46:30", "Zone C"), ("00:49:30", "Zone D"), ("00:49:45", "Gate A"), ("00:50:30", "Gate B"),
    ("00:51:30", "Zone C"), ("00:52:30", "Zone D"), ("00:53:30", "Gate A"),
)
GPS_DEGRADED = ("00:38:00", "00:38:30")
LINK_DROPOUT = ("00:44:00", "00:46:00")          # inclusive: no telemetry recorded

# (time, location in the frame, what the camera shows)
FRAMES: tuple[tuple[str, str, str], ...] = (
    ("00:30:00", "Gate A", "Drone airborne above the dock beside the main gate; perimeter clear"),
    ("00:31:00", "Gate A", "Main gate closed, no activity at the entrance"),
    ("00:32:20", "Gate B", "Gate B barrier down, entrance clear"),
    ("00:33:40", "Zone C", "Grain storage doors closed, nothing unusual"),
    ("00:34:30", "Zone C", "Grain storage roof vents closed, area clear"),
    ("00:35:10", "Zone D", "Boundary fence intact, nothing unusual"),
    ("00:36:40", "Gate A", "Main gate approach road empty"),
    ("00:37:07", "Gate A", "An unknown white van parked near the main gate with headlights off"),
    ("00:38:00", "Gate A", "A white van parked near the main gate, engine running"),
    ("00:39:30", "Gate B", "A person walking along the fence near Gate B"),
    ("00:41:00", "Gate B", "A person standing beside the Gate B barrier"),
    ("00:42:10", "Gate B", "Gate B entrance clear, no one in view"),
    ("00:43:20", "Gate A", "A white van moving slowly along the warehouse access road"),
    ("00:44:50", "Zone D", "Boundary fence intact, nothing unusual"),
    ("00:45:15", "Zone D", "Boundary fence intact, gate in the fence locked"),
    ("00:47:00", "Zone C", "An unidentified person near the grain storage doors"),
    ("00:47:30", "Zone C", "A person standing at the grain storage doors"),
    ("00:48:10", "Zone C", "Grain storage doors closed, area now clear"),
    ("00:48:55", "Zone D", "Boundary fence intact, nothing unusual"),
    ("00:50:00", "Gate A", "Main gate closed, access road empty"),
    ("00:51:00", "Gate B", "Gate B barrier down, entrance clear"),
    ("00:52:00", "Zone C", "Grain storage doors closed, area clear"),
    ("00:53:00", "Zone D", "Boundary fence intact, nothing unusual"),
    ("00:54:00", "Gate A", "Drone descending to the dock beside the main gate; perimeter clear"),
)


def _at(hhmmss: str) -> datetime:
    return datetime.combine(STARTED_AT.date(), datetime.strptime(hhmmss, "%H:%M:%S").time())


def zone_at(when: datetime) -> str:
    """The zone the flight plan puts the drone over at `when`."""
    zone = FLIGHT_PLAN[0][1]
    for start, name in FLIGHT_PLAN:
        if _at(start) <= when:
            zone = name
    return zone


def battery_at(when: datetime) -> float:
    ticks = (when - STARTED_AT) // TELEMETRY_INTERVAL
    return round(40.0 - 0.45 * ticks, 2)


def demo_mission() -> VideoMission:
    return VideoMission(
        mission_id=DEMO_MISSION_ID, mission_name="Night perimeter patrol (simulated)",
        source_id=SOURCE_ID, drone_id=DRONE_ID, property_id=PROPERTY_ID, simulated=True,
        metadata={"data_origin": "simulated", "scenario": "night-patrol-v1",
                  "note": "Generated demo data; no live drone or video stream."})


def demo_frames() -> list[VideoFrame]:
    frames = []
    for hhmmss, location, text in FRAMES:
        at = _at(hhmmss)
        number = int((at - STARTED_AT).total_seconds()) * FPS + 1
        frames.append(VideoFrame(mission_id=DEMO_MISSION_ID, frame_number=number, timestamp=at,
                                 description=text, source_id=SOURCE_ID, location_id=location,
                                 metadata={"data_origin": "simulated"}))
    return frames


def demo_telemetry() -> list[TelemetryRecord]:
    records = []
    dropout = (_at(LINK_DROPOUT[0]), _at(LINK_DROPOUT[1]))
    degraded = {_at(t) for t in GPS_DEGRADED}
    tick, at = 0, STARTED_AT
    while at <= ENDED_AT:
        tick += 1
        if not dropout[0] <= at <= dropout[1]:
            zone = zone_at(at)
            lat, lon = ZONE_CENTRE[zone]
            jitter = ((tick * 7) % 5 - 2) * 0.00001            # deterministic hover drift
            no_gps = at in degraded
            first_or_last = at in (STARTED_AT, ENDED_AT)
            records.append(TelemetryRecord(
                mission_id=DEMO_MISSION_ID, sequence=tick, drone_id=DRONE_ID, timestamp=at,
                latitude=None if no_gps else round(lat + jitter, 6),
                longitude=None if no_gps else round(lon - jitter, 6),
                altitude_m=12.0 if first_or_last else 38.0 + (tick % 4),
                heading_deg=None if no_gps else ZONE_HEADING[zone],
                speed_mps=0.0 if first_or_last else 4.0 + (tick % 3) * 0.5,
                battery_pct=battery_at(at), location_id=zone,
                metadata={"data_origin": "simulated", **({"gps": "degraded"} if no_gps else {})}))
        at += TELEMETRY_INTERVAL
    return records


def demo_recording() -> MissionRecording:
    """The complete simulated mission, ready for ``MissionIngestion.import_recording``."""
    return MissionRecording(mission=demo_mission(), started_at=STARTED_AT, ended_at=ENDED_AT,
                            frames=demo_frames(), telemetry=demo_telemetry())
