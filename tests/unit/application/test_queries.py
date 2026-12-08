"""Incident and analytics queries that used to live inside the dashboard."""
import pytest

from aegis.application.analytics import frame_severity, severity_counts, severity_of_frame_id, zone_metrics
from aegis.application.incidents import get_incident, incident_evidence, priority_queue, rules_fired
from aegis.bootstrap.container import build_pipeline, demo_observations
from aegis.domain.security_rules.entities import Level


@pytest.fixture
def pipeline():
    p = build_pipeline()
    p.run(demo_observations())
    return p


def test_evidence_lists_the_recorded_frames_with_their_hits(pipeline):
    person = next(i for i in pipeline.incidents.incidents if i.key == "person:Gate A")
    evidence = incident_evidence(pipeline, person)
    assert [e.frame_id for e in evidence] == person.evidence_frame_ids
    assert all(e.location == "Gate A" for e in evidence)
    assert evidence[-1].level == Level.CRITICAL
    assert rules_fired(evidence) == {2: "Person in restricted area at night",
                                     4: "Person loitering near gate"}


def test_get_incident(pipeline):
    assert get_incident(pipeline, 3).key == "person:Gate A"
    assert get_incident(pipeline, 999) is None


def test_priority_queue_is_most_severe_then_newest(pipeline):
    ranked = priority_queue(pipeline.incidents.incidents)
    assert [i.level for i in ranked] == [Level.CRITICAL, Level.CRITICAL,
                                         Level.MEDIUM, Level.MEDIUM, Level.LOW]
    assert ranked[0].opened_at > ranked[1].opened_at


def test_frame_severity(pipeline):
    quiet, smoke = pipeline.frames[1], pipeline.frame(10)
    assert frame_severity(quiet) is None
    assert frame_severity(smoke) == Level.CRITICAL
    assert severity_of_frame_id(pipeline, 10) == Level.CRITICAL
    assert severity_of_frame_id(pipeline, 999) is None


def test_severity_counts_include_every_level(pipeline):
    assert severity_counts(pipeline.incidents.incidents) == {
        Level.LOW: 1, Level.MEDIUM: 2, Level.HIGH: 0, Level.CRITICAL: 2}


def test_zone_metrics(pipeline):
    gate_a = zone_metrics(pipeline, "Gate A")
    assert (gate_a.frames, gate_a.incidents, gate_a.highest) == (5, 1, Level.CRITICAL)
    zone_d = zone_metrics(pipeline, "Zone D")
    assert zone_d.open_incidents == 1 and zone_d.highest == Level.MEDIUM      # the low-battery incident
