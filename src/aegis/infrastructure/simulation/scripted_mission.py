"""The scripted day as an explicit SIMULATED mission (Phase 1, decision D5).

SCRIPTED DEMO DATA. The dashboard replays the scripted day (``demo_scenario``) inside
one browser session, where its observations and incidents get session-scoped IDs
(``OBS-n``, ``INC-n``) and are never stored as evidence. This module turns the SAME
eleven observations into one stored, simulated mission, so the day can be analysed
and cited with persisted evidence IDs like any other mission:

    observation  ->  video frame   (description = camera text, location = drone location)
                 ->  telemetry     (same timestamp, so the correlation is EXACT;
                                    battery and altitude as scripted; no position)

Nothing is inferred or added: the frame and telemetry fields that the scripted day
does not have (GPS position, heading, speed, image) stay empty. Built from fixed
constants, so every load produces identical records and identical IDs.

Importing is explicit (``scripts/load_scripted_mission.py``) and idempotent; it never
happens automatically, and it does not change the session replay or its reviews (D6).
"""
from __future__ import annotations

from aegis.domain.observations import Observation
from aegis.domain.telemetry import TelemetryRecord
from aegis.domain.video import MissionRecording, VideoFrame, VideoMission
from aegis.infrastructure.simulation.demo_scenario import build_day_story

SCRIPTED_MISSION_ID = "AEGIS-SCRIPTED-DAY"
DRONE_ID = "drone-01"
SOURCE_ID = "scripted-day-camera"
PROPERTY_ID = "demo-warehouse"
ORIGIN = {"data_origin": "simulated", "scenario": "scripted-day-v1"}


def scripted_mission() -> VideoMission:
    return VideoMission(
        mission_id=SCRIPTED_MISSION_ID, mission_name="Scripted day at the grain warehouse (simulated)",
        source_id=SOURCE_ID, drone_id=DRONE_ID, property_id=PROPERTY_ID, simulated=True,
        metadata=ORIGIN | {"note": "The dashboard's scripted day, stored as a mission. Hand-written text "
                                   "observations; no drone, camera or video file is involved."})


def _frame(n: int, obs: Observation) -> VideoFrame:
    return VideoFrame(mission_id=SCRIPTED_MISSION_ID, frame_number=n, timestamp=obs.timestamp,
                      description=obs.camera_text, source_id=SOURCE_ID, location_id=obs.drone_location,
                      metadata=dict(ORIGIN))


def _telemetry(n: int, obs: Observation) -> TelemetryRecord:
    return TelemetryRecord(mission_id=SCRIPTED_MISSION_ID, sequence=n, drone_id=DRONE_ID,
                           timestamp=obs.timestamp, altitude_m=obs.altitude_m, battery_pct=obs.battery_pct,
                           location_id=obs.drone_location, metadata=dict(ORIGIN))


def scripted_mission_recording() -> MissionRecording:
    """The scripted day: one frame and one telemetry record per observation, in time order."""
    story = build_day_story()
    return MissionRecording(
        mission=scripted_mission(), started_at=story[0].timestamp, ended_at=story[-1].timestamp,
        frames=[_frame(n, obs) for n, obs in enumerate(story, start=1)],
        telemetry=[_telemetry(n, obs) for n, obs in enumerate(story, start=1)])
