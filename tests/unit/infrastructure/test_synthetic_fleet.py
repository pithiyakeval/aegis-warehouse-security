"""The synthetic fleet generator: deterministic, clearly simulated, inside the four zones,
and shaped so the existing correlation and rules can work on it."""
import dataclasses
from datetime import datetime, timedelta

import pytest

from aegis.domain.evidence import reserved_mission_id_reason
from aegis.domain.video import MissionStatus
from aegis.infrastructure.perception.keyword_reader import read_camera_text
from aegis.infrastructure.simulation.synthetic_fleet import (
    FLEET_IDS,
    PLANS,
    ROUTINE,
    SEED_BATCH,
    SYNTHETIC_PREFIX,
    ZONE_CENTRE,
    Event,
    fleet_fingerprint,
    fleet_recordings,
)

# Pinned: any change to a generated record changes this and must be deliberate (a new batch).
FINGERPRINT = "70aa9cd91413103f7664942ee5fcbdce7ba6fa2818a00515ac9492a88e34dc62"
TOLERANCE = timedelta(seconds=10)
DEMO_STARTS = datetime(2026, 12, 8, 0, 30)


def test_the_fleet_is_identical_on_every_build():
    first, second = fleet_recordings(), fleet_recordings()
    assert [(p, r.mission, list(r.frames), list(r.telemetry)) for p, r in first] == \
        [(p, r.mission, list(r.frames), list(r.telemetry)) for p, r in second]
    assert fleet_fingerprint() == fleet_fingerprint() == FINGERPRINT


def test_twelve_missions_eleven_completed_one_failed_with_the_agreed_sizes():
    fleet = fleet_recordings()
    assert [p.mission_id for p, _ in fleet] == [f"AEGIS-SYN-{n:03d}" for n in range(1, 13)] == list(FLEET_IDS)
    assert sum(p.failed for p, _ in fleet) == 1 and next(p for p, _ in fleet if p.failed).number == 7
    assert sum(len(r.frames) for _, r in fleet) == 371            # about 360 agreed
    assert sum(len(r.telemetry) for _, r in fleet) == 399         # about 400 agreed


def test_ids_stay_in_the_synthetic_namespace_and_are_not_reserved():
    for mission_id in FLEET_IDS:
        assert mission_id.startswith(SYNTHETIC_PREFIX)
        assert reserved_mission_id_reason(mission_id) is None
        assert mission_id not in ("AEGIS-DEMO-001", "AEGIS-SCRIPTED-DAY")
    for _, rec in fleet_recordings():
        assert all(f.frame_id.startswith(f"{rec.mission.mission_id}-F") for f in rec.frames)
        assert all(t.telemetry_id.startswith(f"{rec.mission.mission_id}-T") for t in rec.telemetry)


def test_every_mission_frame_and_telemetry_record_is_marked_simulated():
    for _, rec in fleet_recordings():
        m = rec.mission
        assert m.simulated and m.status is MissionStatus.CREATED and m.mission_name.endswith("(simulated)")
        assert m.metadata["data_origin"] == "simulated" and m.metadata["seed_batch"] == SEED_BATCH
        for record in (*rec.frames, *rec.telemetry):
            assert record.metadata["data_origin"] == "simulated"
            assert record.metadata["seed_batch"] == SEED_BATCH


def test_records_fit_their_mission_and_the_four_existing_zones():
    for _, rec in fleet_recordings():
        assert rec.ended_at <= DEMO_STARTS                          # all in the past, before the demo
        numbers = [f.frame_number for f in rec.frames]
        assert numbers == sorted(set(numbers))
        times = [f.timestamp for f in rec.frames]
        assert times == sorted(times) and rec.started_at <= times[0] and times[-1] <= rec.ended_at
        assert all(rec.started_at <= t.timestamp <= rec.ended_at for t in rec.telemetry)
        assert {f.location_id for f in rec.frames} <= set(ZONE_CENTRE)
        assert {t.location_id for t in rec.telemetry} <= set(ZONE_CENTRE)
        assert len({t.sequence for t in rec.telemetry}) == len(rec.telemetry)
        assert all(t.drone_id == rec.mission.drone_id for t in rec.telemetry)


def test_frames_without_nearby_telemetry_are_only_the_deliberate_gaps():
    for plan, rec in fleet_recordings():
        ticks = [t.timestamp for t in rec.telemetry]
        unmatched = [f for f in rec.frames if not any(abs(f.timestamp - t) <= TOLERANCE for t in ticks)]
        expected = 4 if plan.mission_id == "AEGIS-SYN-007" else 2 if plan.mission_id == "AEGIS-SYN-011" else 0
        assert len(unmatched) == expected, plan.mission_id


def test_routine_camera_text_names_nothing_the_reader_detects():
    for texts in ROUTINE.values():
        for text in texts:
            assert read_camera_text(text) == [], text


def test_the_battery_crosses_the_low_limit_only_where_rule_6_is_designed():
    for plan, rec in fleet_recordings():
        low = any(t.battery_pct is not None and t.battery_pct < 20 for t in rec.telemetry)
        assert low == (6 in plan.expected_rules), plan.mission_id


def test_failed_mission_loses_telemetry_before_its_video_and_ends_after_both():
    plan, rec = next((p, r) for p, r in fleet_recordings() if p.failed)
    assert plan.failure_reason and "simulated" in plan.failure_reason
    assert max(t.timestamp for t in rec.telemetry) < max(f.timestamp for f in rec.frames) < rec.ended_at


def test_plans_reject_events_outside_the_mission_or_zones():
    with pytest.raises(ValueError):
        dataclasses.replace(PLANS[0], events=(Event(999, "Gate A", "x"),))
    with pytest.raises(ValueError):
        dataclasses.replace(PLANS[0], events=(Event(1, "Zone Z", "x"),))
