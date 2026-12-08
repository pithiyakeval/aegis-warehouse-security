"""Event queries over the processed demo day: filters, ordering, detail and incident links."""
from datetime import datetime

import pytest

from aegis.application.events import EventFilter, EventKind, event_detail, search_events
from aegis.bootstrap.container import build_demo_pipeline, demo_observations
from aegis.domain.security_rules.entities import Level


@pytest.fixture(scope="module")
def day():
    p = build_demo_pipeline()
    p.run(demo_observations())
    return p


def test_every_observation_is_an_event_newest_first(day):
    events = search_events(day)
    assert len(events) == len(day.frames) == 11
    assert [e.timestamp for e in events] == sorted((e.timestamp for e in events), reverse=True)
    assert all(e.observation_id == f"OBS-{e.frame_id}" for e in events)


def test_filters_match_the_recorded_pipeline_results(day):
    gate_a = search_events(day, EventFilter(location="Gate A"))
    assert gate_a and {e.location for e in gate_a} == {"Gate A"}
    critical = search_events(day, EventFilter(level=Level.CRITICAL))
    assert critical
    assert all(max(h.level for h in day.frame(e.frame_id).hits) == Level.CRITICAL for e in critical)
    vehicles = search_events(day, EventFilter(object_type="vehicle"))
    assert vehicles and all(any(d.object_type == "vehicle" for d in e.detections) for e in vehicles)
    smoke = search_events(day, EventFilter(text="SMOKE"))                  # case-insensitive
    assert smoke and all("smoke" in e.raw_text.lower() for e in smoke)


def test_event_types(day):
    hits = search_events(day, EventFilter(kinds=frozenset({EventKind.RULE_HIT, EventKind.NOTIFICATION})))
    assert sum(e.rule_hits for e in hits) == day.stats()["raw_rule_hits"]
    notified = search_events(day, EventFilter(kinds=frozenset({EventKind.NOTIFICATION})))
    assert sum(e.notifications for e in notified) == day.stats()["notifications_sent"]
    detected = search_events(day, EventFilter(has_detections=True))
    assert all(e.detections for e in detected)
    quiet = search_events(day, EventFilter(kinds=frozenset({EventKind.QUIET})))
    assert all(not e.detections and not e.rule_hits for e in quiet)
    loud = search_events(day, EventFilter(kinds=frozenset(set(EventKind) - {EventKind.QUIET})))
    assert len(quiet) + len(loud) == 11


def test_time_window_and_reversed_range(day):
    start, end = datetime(2026, 12, 7, 0, 0), datetime(2026, 12, 7, 2, 0)
    window = search_events(day, EventFilter(start=start, end=end))
    assert window and all(start <= e.timestamp <= end for e in window)
    with pytest.raises(ValueError):
        search_events(day, EventFilter(start=end, end=start))


def test_detail_links_hits_and_the_incidents_citing_it(day):
    incident = next(i for i in day.incidents.incidents if i.key == "person:Gate A")
    frame_id = incident.evidence_frame_ids[0]
    detail = event_detail(day, frame_id)
    assert detail is not None
    assert incident in detail.incidents and incident.id in detail.record.incident_ids
    assert list(detail.hits) == day.frame(frame_id).hits
    assert event_detail(day, 99_999) is None
