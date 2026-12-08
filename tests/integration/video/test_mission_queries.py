"""Read-side queries: mission overview, frame lookup and search, telemetry, timeline."""
from datetime import datetime, timedelta

import pytest

from aegis.application.video_queries import TimelineKind
from aegis.bootstrap.container import DEMO_MISSION_ID, build_video_intelligence
from aegis.core.exceptions import RecordNotFoundError
from aegis.domain.telemetry import CorrelationQuality
from aegis.domain.video import VideoFrame, VideoMission

DAY = datetime(2026, 12, 8)


@pytest.fixture
def store():
    vi = build_video_intelligence(database_path=":memory:")
    vi.load_demo_mission()
    yield vi
    vi.close()


def at(hhmmss: str) -> datetime:
    return datetime.combine(DAY.date(), datetime.strptime(hhmmss, "%H:%M:%S").time())


def test_mission_overview(store):
    s = store.queries.get_mission(DEMO_MISSION_ID)
    assert s.mission.simulated and s.mission.drone_id == "drone-01"
    assert (s.mission.frame_count, s.telemetry_count) == (24, 45)
    assert s.correlation_counts == {CorrelationQuality.EXACT: 13, CorrelationQuality.APPROXIMATE: 9,
                                    CorrelationQuality.MISSING: 2}
    assert s.correlation_up_to_date
    assert store.queries.get_mission("NOPE") is None


def test_list_missions(store):
    page = store.queries.list_missions()
    assert [m.mission_id for m in page.items] == [DEMO_MISSION_ID] and not page.has_more


def test_frame_with_correlated_telemetry(store):
    v = store.queries.get_frame("AEGIS-DEMO-001-F012811")             # 00:37:07, the unknown van
    assert v.frame.timestamp == at("00:37:07") and "unknown white van" in v.frame.description
    assert v.link.quality is CorrelationQuality.APPROXIMATE
    assert v.telemetry.telemetry_id == "AEGIS-DEMO-001-T000015"
    assert store.queries.get_frame("AEGIS-DEMO-001-F999999") is None


def test_search_by_location_time_and_text(store):
    q = store.queries
    zone_c = q.search_frames(mission_id=DEMO_MISSION_ID, location_id="Zone C").items
    assert zone_c and {v.frame.location_id for v in zone_c} == {"Zone C"}
    window = q.search_frames(mission_id=DEMO_MISSION_ID, start=at("00:47:00"), end=at("00:48:00")).items
    assert [v.frame.timestamp for v in window] == [at("00:47:00"), at("00:47:30")]
    vans = q.search_frames(text="white van").items
    assert [v.frame.timestamp for v in vans] == [at("00:37:07"), at("00:38:00"), at("00:43:20")]
    assert all(v.link is not None for v in vans)
    assert q.search_frames(text="person", location_id="Gate B").total == 2
    with pytest.raises(ValueError):
        q.search_frames(start=at("00:50:00"), end=at("00:40:00"))


def test_telemetry_by_time_range(store):
    page = store.queries.telemetry(DEMO_MISSION_ID, start=at("00:43:00"), end=at("00:47:00"))
    assert [r.timestamp for r in page.items] == [at("00:43:00"), at("00:43:30"),       # dropout between
                                                 at("00:46:30"), at("00:47:00")]
    last = store.queries.telemetry(DEMO_MISSION_ID, limit=10, offset=40).items[-1]
    assert last.battery_pct == 17.95                                                    # 40 - 49 x 0.45


def test_timeline_runs_from_start_to_completion(store):
    t = store.queries.timeline(DEMO_MISSION_ID)
    kinds = [e.kind for e in t.entries]
    assert kinds[0] is TimelineKind.MISSION_STARTED and kinds[-1] is TimelineKind.MISSION_COMPLETED
    assert kinds.count(TimelineKind.FRAME) == 24 and t.frames_total == 24 and not t.has_more_frames
    stamps = [e.timestamp for e in t.entries]
    assert stamps == sorted(stamps)


def test_timeline_is_paginated(store):
    first = store.queries.timeline(DEMO_MISSION_ID, limit=10)
    last = store.queries.timeline(DEMO_MISSION_ID, limit=10, offset=20)
    assert first.entries[0].kind is TimelineKind.MISSION_STARTED and first.has_more_frames
    assert first.entries[-1].kind is TimelineKind.FRAME
    assert last.entries[-1].kind is TimelineKind.MISSION_COMPLETED and len(last.entries) == 5
    with pytest.raises(RecordNotFoundError):
        store.queries.timeline("NOPE")


def test_failed_mission_timeline_and_uncorrelated_frames(store):
    m = VideoMission(mission_id="MSN-REAL", mission_name="Day patrol", source_id="cam-1", drone_id="drone-02",
                     property_id="site-1")
    store.ingestion.create_mission(m)
    store.ingestion.start_mission("MSN-REAL", DAY)
    store.ingestion.ingest_frame(VideoFrame(mission_id="MSN-REAL", frame_number=1, timestamp=DAY,
                                            description="Gate A clear", source_id="cam-1"))
    s = store.queries.get_mission("MSN-REAL")
    assert not s.correlation_up_to_date
    assert store.queries.get_frame("MSN-REAL-F000001").link is None        # never correlated: no guess
    store.ingestion.fail_mission("MSN-REAL", DAY + timedelta(minutes=2), "Battery fault")
    t = store.queries.timeline("MSN-REAL")
    assert t.entries[-1].kind is TimelineKind.MISSION_FAILED and "Battery fault" in t.entries[-1].summary
