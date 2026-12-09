"""Optional battery and altitude (decision D2): a missing reading is never treated as a good one."""
from dataclasses import fields
from datetime import datetime

import pytest

from aegis.domain.observations import Observation, ParsedObservation
from aegis.domain.security_rules.engine import (
    FRAME_RULES,
    RULES_NEEDING_BATTERY,
    evaluate,
    rule6_battery_low,
)
from aegis.domain.security_rules.entities import DEFAULT
from aegis.domain.sightings import Sighting
from aegis.infrastructure.perception.keyword_reader import read_observation

TS = datetime(2026, 12, 8, 0, 53)


def parsed(battery, altitude=30.0) -> ParsedObservation:
    return ParsedObservation(timestamp=TS, location="Zone D", altitude_m=altitude, battery_pct=battery,
                             detections=[], raw_text="Perimeter fence intact.", reader="keyword")


def test_battery_and_altitude_may_be_unknown():
    p = parsed(None, None)
    assert p.battery_pct is None and p.altitude_m is None


def test_unknown_battery_does_not_fire_the_battery_rule():
    # The engine cannot evaluate it. Callers that can lack the reading (mission
    # analysis) record rule 6 as unavailable; see test_incident_records.
    assert rule6_battery_low(parsed(None), DEFAULT) is None
    assert evaluate(parsed(None), []) == []


@pytest.mark.parametrize(("battery", "shown"), [(19.3, "19.3%"), (18, "18%")])
def test_battery_keeps_the_source_precision(battery, shown):
    hit = rule6_battery_low(parsed(battery), DEFAULT)
    assert hit is not None and hit.rule_id == 6
    assert hit.title.startswith(f"Drone battery low ({shown})")


def test_typed_observations_still_produce_integer_readings():
    p = read_observation(Observation(timestamp=TS, drone_location="Gate A", altitude_m=25, battery_pct=18,
                                     camera_text="Quiet."))
    assert type(p.battery_pct) is int and p.battery_pct == 18
    assert p.altitude_m == 25


def test_threshold_boundary_is_unchanged():
    assert rule6_battery_low(parsed(20), DEFAULT) is None
    assert rule6_battery_low(parsed(19.99), DEFAULT) is not None


def test_rules_needing_battery_matches_the_engine():
    """Exactly the frame rules that fire on an empty battery, and no sighting rule can read it."""
    fired = {rule(parsed(0), DEFAULT).rule_id for rule in FRAME_RULES if rule(parsed(0), DEFAULT)}
    assert fired == RULES_NEEDING_BATTERY == {6}
    assert not any("battery" in f.name for f in fields(Sighting))
