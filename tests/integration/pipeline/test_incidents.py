"""Tests for incidents + the full pipeline."""
from datetime import datetime

import pytest

from aegis.bootstrap.container import build_pipeline
from aegis.domain.observations import Observation
from aegis.domain.security_rules.entities import Level, RuleConfig
from aegis.infrastructure.simulation.demo_scenario import build_day_story


def obs(day_time: str, loc: str, text: str, batt: int = 90) -> Observation:
    return Observation(timestamp=datetime.fromisoformat(day_time),
                       drone_location=loc, altitude_m=20,
                       battery_pct=batt, camera_text=text)


PERSON = "An unidentified person standing at the gate"


# ---- the headline fix: one person, four frames, ONE incident ----------------

def test_person_over_four_frames_is_one_incident():
    brain = build_pipeline()
    for t in ["00:30", "00:31", "00:32", "00:36"]:
        brain.process(obs(f"2026-12-07 {t}", "Gate A", PERSON))
    incidents = brain.incidents.incidents
    assert len(incidents) == 1
    assert incidents[0].observations == 4
    assert incidents[0].level == Level.CRITICAL


def test_only_new_information_notifies_the_owner():
    brain = build_pipeline()
    kinds = []
    for t in ["00:30", "00:31", "00:32", "00:36"]:
        kinds.append([n.kind for n in brain.process(obs(f"2026-12-07 {t}", "Gate A", PERSON)).notifications])
    # 00:30 opens it, 00:31/00:32 are silent repeats, 00:36 adds "loitering"
    assert kinds == [["NEW"], [], [], ["UPDATED"]]


def test_update_message_carries_the_loitering_news():
    brain = build_pipeline()
    for t in ["00:30", "00:31", "00:32"]:
        brain.process(obs(f"2026-12-07 {t}", "Gate A", PERSON))
    (note,) = brain.process(obs("2026-12-07 00:36", "Gate A", PERSON)).notifications
    assert "loitering" in note.title.lower()
    assert "6 minutes" in note.reason


# ---- escalation -------------------------------------------------------------

def test_incident_escalates_from_high_to_critical_when_night_begins():
    brain = build_pipeline()
    seen = []
    for t in ["21:50", "21:55", "21:58", "22:00"]:
        r = brain.process(obs(f"2026-12-06 {t}", "Gate A", "A person standing at the gate"))
        seen.append([(n.kind, n.level.name) for n in r.notifications])
    # 21:55 loitering (5 min) opens a HIGH incident; 22:00 night makes it CRITICAL
    assert seen == [[], [("NEW", "HIGH")], [], [("ESCALATED", "CRITICAL")]]
    assert len(brain.incidents.incidents) == 1


def test_two_rules_firing_in_the_same_first_frame_make_one_notification():
    brain = build_pipeline(rule_config=RuleConfig(loiter_minutes=0))     # rule 4 fires immediately
    (note,) = brain.process(obs("2026-12-07 00:30", "Gate A", PERSON)).notifications
    assert note.kind == "NEW" and note.level == Level.CRITICAL   # the most serious wins


# ---- closing and re-opening -------------------------------------------------

def test_incident_closes_after_quiet_spell_and_a_return_is_a_new_incident():
    brain = build_pipeline()
    brain.process(obs("2026-12-07 00:30", "Gate A", PERSON))
    brain.process(obs("2026-12-07 00:50", "Gate A", PERSON))      # 20 min later > 10
    assert len(brain.incidents.incidents) == 2
    assert brain.incidents.incidents[0].status == "closed"


def test_smoke_stays_one_incident_much_longer_than_other_things():
    brain = build_pipeline()
    brain.process(obs("2026-12-07 01:15", "Zone C", "Smoke rising near the storage"))
    brain.process(obs("2026-12-07 01:45", "Zone C", "Smoke rising near the storage"))   # 30 min
    assert len(brain.incidents.incidents) == 1                     # not auto-closed


def test_smoke_in_two_places_is_two_incidents():
    brain = build_pipeline()
    brain.process(obs("2026-12-07 01:15", "Zone C", "Smoke rising"))
    brain.process(obs("2026-12-07 01:20", "Zone D", "Smoke rising"))
    assert len(brain.incidents.incidents) == 2


def test_quiet_frames_send_nothing():
    brain = build_pipeline()
    r = brain.process(obs("2026-12-06 11:00", "Zone D", "Boundary wall clear, nothing unusual"))
    assert r.hits == [] and r.notifications == []


# ---- every notification is actionable ---------------------------------------

def test_every_notification_has_reason_and_action():
    brain = build_pipeline()
    notes = brain.run(build_day_story())
    assert notes
    for n in notes:
        assert n.reason and n.recommendation and n.title


# ---- the whole warehouse day ------------------------------------------------

@pytest.fixture
def day():
    brain = build_pipeline()
    notes = brain.run(build_day_story())
    return brain, notes


def test_day_story_notification_sequence(day):
    _, notes = day
    assert [(f"{n.timestamp:%d %H:%M}", n.kind, n.level.name) for n in notes] == [
        ("06 14:00", "NEW", "LOW"),          # repeat truck
        ("06 20:00", "NEW", "MEDIUM"),       # animal
        ("07 00:30", "NEW", "CRITICAL"),     # person at gate
        ("07 00:36", "UPDATED", "CRITICAL"), # ...now loitering
        ("07 01:15", "NEW", "CRITICAL"),     # smoke
        ("07 03:00", "NEW", "MEDIUM"),       # battery
    ]


def test_day_story_nine_raw_hits_become_five_incidents(day):
    brain, _ = day
    assert brain.stats() == {"frames": 11, "raw_rule_hits": 9,
                             "incidents": 5, "notifications_sent": 6}


def test_day_story_incident_details(day):
    brain, _ = day
    by_key = {i.key: i for i in brain.incidents.incidents}
    person = by_key["person:Gate A"]
    assert person.level == Level.CRITICAL and person.rules == {2, 4}
    assert person.duration_minutes == 6
    assert by_key["hazard:smoke:Zone C"].level == Level.CRITICAL
    assert [i.key for i in brain.incidents.open_incidents()] == ["drone_battery"]


def test_owner_asks_any_suspicious_activity_near_gate_a(day):
    brain, _ = day
    found = brain.incidents.search(location="Gate A", min_level=Level.HIGH)
    assert len(found) == 1
    assert found[0].opened_at == datetime(2026, 12, 7, 0, 30)


def test_owner_asks_what_critical_things_happened(day):
    brain, _ = day
    critical = brain.incidents.search(min_level=Level.CRITICAL)
    assert {i.location for i in critical} == {"Gate A", "Zone C"}


# ---- evidence references (needed for evidence-cited AI explanations) ---------

def test_incident_records_exactly_its_evidence_frames():
    brain = build_pipeline()
    brain.run(build_day_story())
    person = next(i for i in brain.incidents.incidents if i.key == "person:Gate A")
    frames = [brain.frame(fid) for fid in person.evidence_frame_ids]
    assert [f.parsed.timestamp.strftime("%H:%M") for f in frames] == ["00:30", "00:31", "00:32", "00:36"]
    assert len(person.evidence_frame_ids) == person.observations
    assert all(f.parsed.location == "Gate A" for f in frames)


def test_every_incident_and_notification_points_at_real_frames():
    brain = build_pipeline()
    brain.run(build_day_story())
    stored = {f["id"] for f in brain.observations.frames()}
    for inc in brain.incidents.incidents:
        assert inc.evidence_frame_ids and set(inc.evidence_frame_ids) <= stored
    for f in brain.frames:
        assert f.frame_id in stored
        for n in f.notifications:
            assert n.frame_id == f.frame_id


def test_reopened_incident_does_not_inherit_old_evidence():
    brain = build_pipeline()
    brain.process(obs("2026-12-07 00:30", "Gate A", PERSON))
    brain.process(obs("2026-12-07 02:00", "Gate A", PERSON))      # long gap -> new incident
    first, second = brain.incidents.incidents
    assert first.key == second.key
    assert first.evidence_frame_ids == [1] and second.evidence_frame_ids == [2]
