"""Rule basis (Phase 1.2): every hit records which inputs it was decided on, and every
notification records the exact hit it was written from. Neither changes what a hit
or notification means (equality is unchanged)."""
from dataclasses import replace
from datetime import datetime, timedelta

import pytest

from aegis.domain.incidents.correlation import IncidentManager
from aegis.domain.observations import Detection, ParsedObservation
from aegis.domain.security_rules.basis import BASIS_KINDS, BasisKind, rule_basis
from aegis.domain.security_rules.engine import RULE_CATALOGUE, evaluate
from aegis.domain.security_rules.entities import DEFAULT, RuleConfig
from aegis.domain.sightings import Sighting

NIGHT = datetime(2026, 12, 8, 0, 30)


def parsed(location="Gate A", ts=NIGHT, battery: float | None = 90.0, detections=()) -> ParsedObservation:
    return ParsedObservation(timestamp=ts, location=location, altitude_m=30.0, battery_pct=battery,
                             detections=list(detections), raw_text="text", reader="keyword")


def sighting(detection: Detection, location="Gate A", ts=NIGHT, **kw) -> Sighting:
    fields = {"detection": detection, "timestamp": ts, "location": location, "frame_id": 1, "visit_no": 1,
              "is_new_visit": True, "visit_start": ts, "dwell_minutes": 0.0, "previously_seen": None} | kw
    return Sighting(**fields)


PERSON = Detection(object_type="person", label="person", unidentified=True)
VAN = Detection(object_type="vehicle", label="van", colour="white", unidentified=True)
TRUCK = Detection(object_type="vehicle", label="truck", colour="blue")
COW = Detection(object_type="animal", label="cow")
SMOKE = Detection(object_type="smoke", label="smoke")


def only(hits, rule_id):
    (hit,) = [h for h in hits if h.rule_id == rule_id]
    return hit


def test_every_rule_has_a_declared_basis():
    assert set(BASIS_KINDS) == {spec.rule_id for spec in RULE_CATALOGUE}


def test_sighting_hits_point_at_the_detection_that_triggered_them():
    sightings = [sighting(COW, "Zone C"), sighting(SMOKE, "Zone C")]
    hits = evaluate(parsed("Zone C", detections=[COW, SMOKE]), sightings)
    assert only(hits, 5).sighting_index == 0
    assert only(hits, 1).sighting_index == 1


def test_frame_rule_hits_have_no_detection():
    hits = evaluate(parsed("Zone D", battery=12), [])
    assert only(hits, 6).sighting_index is None


def test_the_index_does_not_change_what_a_hit_means():
    (hit,) = evaluate(parsed("Zone C", detections=[COW]), [sighting(COW, "Zone C")])
    assert hit == replace(hit, sighting_index=None)


@pytest.mark.parametrize(("detection", "location", "rule_id", "extra"), [
    (SMOKE, "Zone C", 1, {"grain_zone": "Zone C"}),
    (PERSON, "Gate A", 2, {"night_start_hour": 22, "night_end_hour": 5}),
    (VAN, "Gate B", 3, {"night_start_hour": 22, "night_end_hour": 5}),
    (COW, "Zone C", 5, {"grain_zone": "Zone C"}),
])
def test_detection_rules_cite_the_detection_and_the_thresholds(detection, location, rule_id, extra):
    p = parsed(location, detections=[detection])
    s = [sighting(detection, location)]
    hit = only(evaluate(p, s), rule_id)
    (item,) = rule_basis(hit, p, s, DEFAULT)
    assert item.kind is BasisKind.DETECTION and item.detection_index == 0
    facts = item.facts_dict()
    assert facts["object_type"] == detection.object_type and facts["location"] == location
    assert facts["observed_at"] == NIGHT.isoformat()
    assert {k: facts[k] for k in extra} == extra


def test_loitering_cites_the_presence_history():
    start = NIGHT - timedelta(minutes=7)
    p = parsed("Gate A", ts=NIGHT.replace(hour=10), detections=[PERSON])
    s = [sighting(PERSON, "Gate A", ts=p.timestamp, dwell_minutes=7.0, presence_start=start.replace(hour=9))]
    hit = only(evaluate(p, s), 4)
    detection, history = rule_basis(hit, p, s, DEFAULT)
    assert (detection.kind, history.kind) == (BasisKind.DETECTION, BasisKind.HISTORY)
    assert history.facts_dict() == {"dwell_minutes": 7.0, "presence_start": start.replace(hour=9).isoformat(),
                                    "loiter_minutes": DEFAULT.loiter_minutes}


def test_a_repeat_visit_cites_the_earlier_visit():
    earlier = datetime(2026, 12, 8, 9, 0)
    later = datetime(2026, 12, 8, 14, 0)
    p = parsed("Gate B", ts=later, detections=[TRUCK])
    s = [sighting(TRUCK, "Gate B", ts=later, visit_no=2, visit_start=later, previously_seen=earlier)]
    hit = only(evaluate(p, s), 7)
    _, history = rule_basis(hit, p, s, DEFAULT)
    assert history.facts_dict() == {"visit_no": 2, "is_new_visit": True, "visit_start": later.isoformat(),
                                    "previously_seen": earlier.isoformat(), "repeat_visit_from": 2}


def test_low_battery_cites_the_reading_and_the_limit():
    p = parsed("Zone D", battery=19.3)
    hit = only(evaluate(p, []), 6)
    (item,) = rule_basis(hit, p, [], RuleConfig(battery_low_pct=25))
    assert item.kind is BasisKind.TELEMETRY and item.detection_index is None
    expected = {"battery_pct": 19.3, "battery_low_pct": 25, "evaluated_at": NIGHT.isoformat()}
    assert item.facts_dict() == expected


def test_a_basis_is_never_invented():
    p = parsed("Zone C", detections=[COW])
    s = [sighting(COW, "Zone C")]
    (hit,) = evaluate(p, s)
    with pytest.raises(ValueError):
        rule_basis(replace(hit, sighting_index=None), p, s, DEFAULT)
    with pytest.raises(ValueError):
        rule_basis(replace(hit, sighting_index=3), p, s, DEFAULT)
    battery = only(evaluate(parsed("Zone D", battery=10), []), 6)
    with pytest.raises(ValueError):
        rule_basis(battery, parsed("Zone D", battery=None), [], DEFAULT)


# ---- notifications record their triggering hit --------------------------------

def test_a_new_incident_notification_is_written_from_its_most_serious_hit():
    p = parsed("Gate A", detections=[PERSON])
    s = [sighting(PERSON, "Gate A", dwell_minutes=9.0)]
    hits = evaluate(p, s)                               # rules 2 (CRITICAL) and 4 (HIGH), same key
    (note,) = IncidentManager().process(hits, NIGHT)
    assert note.kind == "NEW" and note.trigger is only(hits, 2)
    assert note.title == note.trigger.title


def test_an_update_notification_is_written_from_the_new_rule():
    m = IncidentManager()
    first = evaluate(parsed("Gate A", detections=[PERSON]), [sighting(PERSON)])
    m.process(first, NIGHT)
    later = NIGHT + timedelta(minutes=6)
    p = parsed("Gate A", ts=later, detections=[PERSON])
    hits = evaluate(p, [sighting(PERSON, ts=later, dwell_minutes=6.0)])
    (note,) = m.process(hits, later)
    assert note.kind == "UPDATED" and note.trigger is only(hits, 4)


def test_the_trigger_does_not_change_what_a_notification_means():
    (note,) = IncidentManager().process(evaluate(parsed("Zone C", detections=[COW]),
                                                 [sighting(COW, "Zone C")]), NIGHT)
    assert note == replace(note, trigger=None)
    assert "trigger" not in repr(note)


@pytest.mark.parametrize(("battery", "shown"),
                         [(15, "15%"), (15.0, "15%"), (19.3, "19.3%"), (18.25, "18.25%")])
def test_a_whole_battery_reading_reads_the_same_stored_or_reported(battery, shown):
    # Telemetry is stored as REAL: 15 comes back as 15.0. Both read "15%"; fractions keep their precision.
    hit = only(evaluate(parsed("Zone D", battery=battery), []), 6)
    assert hit.title.startswith(f"Drone battery low ({shown})") and f"Battery is {shown}" in hit.reason
