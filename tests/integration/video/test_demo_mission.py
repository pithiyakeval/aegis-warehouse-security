"""The simulated demo mission: deterministic, clearly simulated, internally consistent,
and its documented rule outcomes match what the existing rules engine does."""
from datetime import datetime

import pytest

from aegis.application.video import IngestOutcome
from aegis.bootstrap.container import DEMO_MISSION_ID, build_demo_pipeline, build_video_intelligence
from aegis.domain.locations import location_codes
from aegis.domain.observations import Observation
from aegis.domain.telemetry import CorrelationQuality
from aegis.infrastructure.perception.keyword_reader import read_camera_text
from aegis.infrastructure.simulation.demo_mission import (
    ENDED_AT,
    STARTED_AT,
    demo_frames,
    demo_recording,
    demo_telemetry,
)


@pytest.fixture
def store():
    vi = build_video_intelligence(database_path=":memory:")
    vi.load_demo_mission()
    yield vi
    vi.close()


def at(hhmmss: str) -> datetime:
    return datetime.combine(STARTED_AT.date(), datetime.strptime(hhmmss, "%H:%M:%S").time())


def test_demo_data_is_deterministic():
    assert demo_recording() == demo_recording()
    assert [f.frame_id for f in demo_frames()] == [f.frame_id for f in demo_frames()]


def test_frame_ids_are_identical_across_separate_loads(tmp_path):
    ids = []
    for name in ("a.db", "b.db"):
        vi = build_video_intelligence(database_path=str(tmp_path / name))
        vi.load_demo_mission()
        ids.append([v.frame.frame_id for v in vi.queries.search_frames(mission_id=DEMO_MISSION_ID).items])
        vi.close()
    assert ids[0] == ids[1] and ids[0][0] == "AEGIS-DEMO-001-F000001"


def test_everything_is_marked_simulated():
    rec = demo_recording()
    assert rec.mission.simulated and rec.mission.metadata["data_origin"] == "simulated"
    assert all(f.metadata["data_origin"] == "simulated" for f in rec.frames)
    assert all(t.metadata["data_origin"] == "simulated" for t in rec.telemetry)


def test_scenario_shape():
    frames, telemetry = demo_frames(), demo_telemetry()
    assert 20 <= len(frames) <= 30
    assert {f.location_id for f in frames} == set(location_codes())
    assert [f.frame_number for f in frames] == sorted({f.frame_number for f in frames})
    assert all(STARTED_AT <= f.timestamp <= ENDED_AT for f in frames)
    battery = [t.battery_pct for t in telemetry]
    assert battery == sorted(battery, reverse=True) and battery[0] == 40.0 and battery[-1] < 20


def test_deliberate_telemetry_gaps_are_present():
    telemetry = demo_telemetry()
    assert not any(at("00:44:00") <= t.timestamp <= at("00:46:00") for t in telemetry)    # link dropout
    no_gps = [t for t in telemetry if not t.has_position]
    assert [t.timestamp for t in no_gps] == [at("00:38:00"), at("00:38:30")]


def test_loading_twice_creates_no_duplicates(store):
    second = store.load_demo_mission()
    s = store.queries.get_mission(DEMO_MISSION_ID)
    assert (s.mission.frame_count, s.telemetry_count) == (24, 45)
    assert second.frames[IngestOutcome.INSERTED] == 0 and second.telemetry.inserted == 0


def test_correlation_outcomes_are_meaningful(store):
    views = store.queries.search_frames(mission_id=DEMO_MISSION_ID).items
    missing = [v.frame.timestamp for v in views if v.link.quality is CorrelationQuality.MISSING]
    conflicts = [v.frame.timestamp for v in views if v.link.correlation.location_conflict]
    assert missing == [at("00:44:50"), at("00:45:15")]                    # inside the link dropout
    assert conflicts == [at("00:48:55")]
    for v in views:                                                         # no other zone disagreement
        if v.telemetry and v.frame.timestamp != at("00:48:55"):
            assert v.telemetry.location_id == v.frame.location_id


def test_reset_removes_only_the_demo(store):
    from aegis.domain.video import VideoMission
    real = VideoMission(mission_id="MSN-REAL", mission_name="Real", source_id="cam", drone_id="d1",
                        property_id="p1")
    store.ingestion.create_mission(real)
    assert store.remove_demo_mission() is True
    assert [m.mission_id for m in store.queries.list_missions().items] == ["MSN-REAL"]


def test_documented_rule_outcomes_match_the_existing_engine(store):
    """Preview for Stage 4: the demo module promises rules 3, 2, 2, 6, 6. Check the real engine agrees.

    Frames with MISSING telemetry cannot form an Observation (battery/altitude are
    required today); they are quiet descriptions, which is asserted, so skipping
    them hides no alert.
    """
    pipeline = build_demo_pipeline()
    fired = []
    for v in store.queries.search_frames(mission_id=DEMO_MISSION_ID).items:
        if v.telemetry is None:
            assert read_camera_text(v.frame.description) == []
            continue
        result = pipeline.process(Observation(
            timestamp=v.frame.timestamp, drone_location=v.frame.location_id,
            altitude_m=v.telemetry.altitude_m, battery_pct=int(v.telemetry.battery_pct),
            camera_text=v.frame.description))
        fired += [(f"{h.timestamp:%H:%M:%S}", h.rule_id) for h in result.hits]
    pipeline.close()
    assert fired == [("00:37:07", 3), ("00:47:00", 2), ("00:47:30", 2), ("00:53:00", 6), ("00:54:00", 6)]
