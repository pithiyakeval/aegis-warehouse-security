"""Tests for the 7 alert rules."""
from datetime import datetime

import pytest

from aegis.domain.observations import Observation
from aegis.domain.security_rules.engine import evaluate
from aegis.domain.security_rules.entities import Level, RuleConfig
from aegis.infrastructure.database.sqlite.observation_repository import SQLiteObservationRepository
from aegis.infrastructure.perception.keyword_reader import read_observation
from aegis.infrastructure.simulation.demo_scenario import build_day_story


def obs(day_time: str, loc: str, text: str, batt: int = 90) -> Observation:
    return Observation(timestamp=datetime.fromisoformat(day_time),
                       drone_location=loc, altitude_m=20,
                       battery_pct=batt, camera_text=text)


def feed(mem: SQLiteObservationRepository, o: Observation, cfg=None):
    parsed = read_observation(o)
    sightings = mem.save(parsed)
    return evaluate(parsed, sightings) if cfg is None else evaluate(parsed, sightings, cfg)


@pytest.fixture
def mem():
    return SQLiteObservationRepository()


# ---- the five core moments --------------------------------------------------

def test_first_truck_visit_raises_nothing(mem):
    assert feed(mem, obs("2026-12-06 09:00", "Gate B", "A blue truck entering")) == []


def test_second_truck_visit_is_low_alert(mem):
    feed(mem, obs("2026-12-06 09:00", "Gate B", "A blue truck entering"))
    (hit,) = feed(mem, obs("2026-12-06 14:00", "Gate B", "A blue truck entering"))
    assert hit.rule_id == 7 and hit.level == Level.LOW
    assert "visit #2" in hit.title
    assert "09:00" in hit.reason                 # it remembers the morning visit


def test_animal_in_grain_storage_is_medium(mem):
    (hit,) = feed(mem, obs("2026-12-06 20:00", "Zone C", "A stray animal inside the storage"))
    assert hit.rule_id == 5 and hit.level == Level.MEDIUM


def test_alert_raised_at_midnight_for_person(mem):
    (hit,) = feed(mem, obs("2026-12-07 00:30", "Gate A", "An unidentified person standing at the gate"))
    assert hit.rule_id == 2 and hit.level == Level.CRITICAL
    assert hit.title == "Unidentified person at Gate A, 00:30"
    assert "verify" in hit.recommendation.lower()
    assert "criminal" not in hit.recommendation.lower()     # verify, never accuse


def test_smoke_near_grain_is_critical_with_strong_advice(mem):
    (hit,) = feed(mem, obs("2026-12-07 01:15", "Zone C", "Smoke rising near the grain storage building"))
    assert hit.rule_id == 1 and hit.level == Level.CRITICAL
    assert "emergency personnel" in hit.recommendation


def test_smoke_elsewhere_still_critical_but_simpler_advice(mem):
    (hit,) = feed(mem, obs("2026-12-07 01:15", "Zone D", "Smoke rising near the wall"))
    assert hit.level == Level.CRITICAL
    assert "emergency personnel" not in hit.recommendation


# ---- things that must NOT alert ---------------------------------------------

def test_quiet_frame_raises_nothing(mem):
    assert feed(mem, obs("2026-12-06 11:00", "Zone D", "Boundary wall clear, nothing unusual")) == []


def test_person_at_gate_in_daytime_is_not_an_alert(mem):
    assert feed(mem, obs("2026-12-06 14:00", "Gate A", "A person walking in")) == []


def test_animal_outside_grain_zone_is_not_an_alert(mem):
    assert feed(mem, obs("2026-12-06 20:00", "Zone D", "A stray dog near the wall")) == []


# ---- time boundaries --------------------------------------------------------

@pytest.mark.parametrize("when,expected", [
    ("2026-12-06 21:59", False),     # just before night
    ("2026-12-06 22:00", True),      # night begins
    ("2026-12-07 04:59", True),
    ("2026-12-07 05:00", False),     # night ends
])
def test_night_boundaries(mem, when, expected):
    hits = feed(mem, obs(when, "Gate A", "A person standing at the gate"))
    assert any(h.rule_id == 2 for h in hits) is expected


# ---- loitering uses dwell time from memory ----------------------------------

def test_loitering_fires_only_after_5_minutes(mem):
    ids = []
    for t in ["14:00", "14:02", "14:04", "14:05", "14:08"]:
        hits = feed(mem, obs(f"2026-12-06 {t}", "Gate B", "A person standing at the gate"))
        ids.append(any(h.rule_id == 4 for h in hits))
    assert ids == [False, False, False, True, True]     # 5 min reached at 14:05


def test_loitering_threshold_is_configurable(mem):
    cfg = RuleConfig(loiter_minutes=2)
    feed(mem, obs("2026-12-06 14:00", "Gate B", "A person standing"), cfg)
    hits = feed(mem, obs("2026-12-06 14:02", "Gate B", "A person standing"), cfg)
    assert any(h.rule_id == 4 for h in hits)


# ---- unknown vehicle --------------------------------------------------------

def test_unknown_vehicle_after_hours_is_high(mem):
    (hit,) = feed(mem, obs("2026-12-07 02:00", "Gate B", "An unknown white van at the gate"))
    assert hit.rule_id == 3 and hit.level == Level.HIGH


def test_unknown_vehicle_in_daytime_is_not_flagged(mem):
    assert feed(mem, obs("2026-12-06 11:00", "Gate B", "An unknown white van at the gate")) == []


# ---- drone telemetry --------------------------------------------------------

def test_low_battery_alert_uses_telemetry_not_camera(mem):
    (hit,) = feed(mem, obs("2026-12-07 03:00", "Zone D", "Boundary wall clear", batt=15))
    assert hit.rule_id == 6 and hit.level == Level.MEDIUM
    assert "dock" in hit.recommendation


def test_battery_exactly_at_limit_is_ok(mem):
    assert feed(mem, obs("2026-12-07 03:00", "Zone D", "Boundary wall clear", batt=20)) == []


# ---- the whole day ----------------------------------------------------------

def test_full_day_story_raw_hits(mem):
    log = []
    for o in build_day_story():
        for h in feed(mem, o):
            log.append((f"{h.timestamp:%d %H:%M}", h.rule_id, h.level.name))
    assert log == [
        ("06 14:00", 7, "LOW"),
        ("06 20:00", 5, "MEDIUM"),
        ("07 00:30", 2, "CRITICAL"),
        ("07 00:31", 2, "CRITICAL"),
        ("07 00:32", 2, "CRITICAL"),
        ("07 00:36", 2, "CRITICAL"),
        ("07 00:36", 4, "HIGH"),          # 6 min at the gate -> loitering too
        ("07 01:15", 1, "CRITICAL"),
        ("07 03:00", 6, "MEDIUM"),
    ]


def test_people_at_two_different_gates_are_not_loitering(mem):
    """Regression: a person at Gate A then a person at Gate B used to be
    reported as one person loitering at Gate B for 10 minutes."""
    feed(mem, obs("2026-12-06 10:00", "Gate A", "A worker walking near the gate"))
    hits = feed(mem, obs("2026-12-06 10:10", "Gate B", "A worker walking near the gate"))
    assert not any(h.rule_id == 4 for h in hits)


def test_loitering_reason_does_not_claim_identity(mem):
    feed(mem, obs("2026-12-06 14:00", "Gate B", "A person standing at the gate"))
    (hit,) = [h for h in feed(mem, obs("2026-12-06 14:06", "Gate B", "A person standing at the gate"))
              if h.rule_id == 4]
    assert "same person" not in hit.reason.lower()
    assert "6 minutes" in hit.reason


def test_evaluate_stamps_the_frame_id_on_every_hit(mem):
    parsed = read_observation(obs("2026-12-07 01:15", "Zone C", "Smoke rising near a person", batt=10))
    frame_id, sightings = mem.save_frame(parsed)
    hits = evaluate(parsed, sightings, frame_id=frame_id)
    assert len(hits) >= 2 and all(h.frame_id == frame_id for h in hits)
