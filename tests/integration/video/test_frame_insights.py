"""Frame explorer queries: object filter from text-derived detections, combined filters, limits."""
import pytest

from aegis.application import frame_insights as fi
from aegis.application.frame_insights import FrameFilter
from aegis.bootstrap.container import DEMO_MISSION_ID, build_frame_insights, build_video_intelligence


@pytest.fixture
def store():
    s = build_video_intelligence()
    s.load_demo_mission()
    yield s
    s.close()


def test_without_an_object_filter_it_is_the_mission_query(store):
    insights = build_frame_insights(store)
    result = insights.find(FrameFilter(mission_id=DEMO_MISSION_ID, location_id="Zone C"))
    expected = store.queries.search_frames(mission_id=DEMO_MISSION_ID, location_id="Zone C")
    assert [v.frame.frame_id for v in result.items] == [v.frame.frame_id for v in expected.items]
    assert result.total == expected.total == 6 and not result.scan_limited


def test_object_filter_uses_detections_read_from_the_description(store):
    insights = build_frame_insights(store)
    people = insights.find(FrameFilter(mission_id=DEMO_MISSION_ID, object_type="person"))
    assert people.total == len(people.items) > 0
    for v in people.items:
        assert any(d.object_type == "person" for d in insights.detections(v.frame))
    # "nothing unusual" / "no one in view" frames are negated and never match
    assert all("no one" not in v.frame.description.lower() for v in people.items)
    vans_at_gate_a = insights.find(FrameFilter(mission_id=DEMO_MISSION_ID, object_type="vehicle",
                                               location_id="Gate A", text="white"))
    assert vans_at_gate_a.total == 3


def test_limit_caps_items_but_not_the_count(store):
    insights = build_frame_insights(store)
    page = insights.find(FrameFilter(mission_id=DEMO_MISSION_ID, object_type="person"), limit=1)
    assert len(page.items) == 1 and page.total > 1 and page.has_more


def test_scan_limit_is_reported_not_hidden(store, monkeypatch):
    monkeypatch.setattr(fi, "MAX_OBJECT_SCAN", 5)
    monkeypatch.setattr(fi, "MAX_PAGE_SIZE", 5)
    flt = FrameFilter(mission_id=DEMO_MISSION_ID, object_type="vehicle")
    result = build_frame_insights(store).find(flt, limit=5)
    assert result.scan_limited


def test_unknown_object_type_and_bad_limit_are_rejected(store):
    insights = build_frame_insights(store)
    with pytest.raises(ValueError):
        insights.find(FrameFilter(object_type="spaceship"))
    with pytest.raises(ValueError):
        insights.find(FrameFilter(), limit=0)
