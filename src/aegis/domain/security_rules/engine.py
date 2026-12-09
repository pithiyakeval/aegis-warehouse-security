"""The rule engine: decides IF something needs attention, how serious it is,
and what the guard should do.

Rules are plain, visible functions (not a black box), so they are predictable,
testable and easy to explain. To add a rule, write one function and add it to
the list at the bottom.

A rule only DECIDES. It does not remember or de-duplicate. If a person stands at
the gate for 4 frames, rule 2 fires 4 times; the incident manager (next step)
will merge those into ONE incident.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from aegis.domain.observations import ParsedObservation
from aegis.domain.security_rules.entities import DEFAULT, Level, RuleConfig, RuleHit
from aegis.domain.sightings import Sighting

SightingRule = Callable[[Sighting, RuleConfig], RuleHit | None]
FrameRule = Callable[[ParsedObservation, RuleConfig], RuleHit | None]


def is_night(ts: datetime, cfg: RuleConfig) -> bool:
    return ts.hour >= cfg.night_start_hour or ts.hour < cfg.night_end_hour


def _hhmm(ts: datetime) -> str:
    return f"{ts:%H:%M}"


def _who(s: Sighting) -> str:
    return " ".join(w for w in (s.detection.colour, s.detection.label) if w)


# --------------------------------------------------------------------------
# Rules about what the CAMERA sees (one call per detection)
# --------------------------------------------------------------------------

def rule1_smoke_or_fire(s: Sighting, cfg: RuleConfig) -> RuleHit | None:
    if s.detection.object_type not in ("smoke", "fire"):
        return None
    kind = s.detection.object_type
    if s.location == cfg.grain_zone:
        action = ("Notify warehouse management and send emergency personnel to the "
                  "grain storage immediately; grain fires spread fast. Call the fire team.")
    else:
        action = "Send a guard to check now. Call the fire team if it is confirmed."
    return RuleHit(1, "Smoke or fire", Level.CRITICAL,
                   f"{kind.capitalize()} detected at {s.location}, {_hhmm(s.timestamp)}",
                   f"The drone saw {kind} at {s.location} at {_hhmm(s.timestamp)}.",
                   action, s.timestamp, s.location, f"hazard:{kind}:{s.location}")


def rule2_person_restricted_at_night(s: Sighting, cfg: RuleConfig) -> RuleHit | None:
    if s.detection.object_type != "person":
        return None
    if s.location not in cfg.restricted_at_night or not is_night(s.timestamp, cfg):
        return None
    who = "Unidentified person" if s.detection.unidentified else "Person"
    return RuleHit(2, "Person in restricted area at night", Level.CRITICAL,
                   f"{who} at {s.location}, {_hhmm(s.timestamp)}",
                   f"{who} seen at {s.location} at {_hhmm(s.timestamp)}, inside night "
                   f"hours ({cfg.night_start_hour}:00-{cfg.night_end_hour:02d}:00).",
                   "Verify who it is: send a guard to check. Do not assume intent; "
                   "it could be authorised staff.",
                   s.timestamp, s.location, f"person:{s.location}")


def rule3_unknown_vehicle_after_hours(s: Sighting, cfg: RuleConfig) -> RuleHit | None:
    if s.detection.object_type != "vehicle" or not s.detection.unidentified:
        return None
    if not is_night(s.timestamp, cfg):
        return None
    return RuleHit(3, "Unknown vehicle after hours", Level.HIGH,
                   f"Unknown vehicle at {s.location}, {_hhmm(s.timestamp)}",
                   f"An unidentified {_who(s)} was seen at {s.location} at "
                   f"{_hhmm(s.timestamp)}, outside working hours.",
                   "Verify against the gate log and delivery schedule before taking action.",
                   s.timestamp, s.location, f"vehicle_unknown:{s.location}")


def rule4_person_loitering_at_gate(s: Sighting, cfg: RuleConfig) -> RuleHit | None:
    if s.detection.object_type != "person" or s.location not in cfg.gates:
        return None
    if s.dwell_minutes < cfg.loiter_minutes:
        return None
    return RuleHit(4, "Person loitering near gate", Level.HIGH,
                   f"Person loitering at {s.location}, {_hhmm(s.timestamp)}",
                   f"A person has been observed at {s.location} continuously for "
                   f"{s.dwell_minutes:.0f} minutes (limit {cfg.loiter_minutes:.0f}). "
                   f"Text observations cannot confirm it is the same individual.",
                   "Ask security to verify the activity.",
                   s.timestamp, s.location, f"person:{s.location}")


def rule5_animal_in_grain_storage(s: Sighting, cfg: RuleConfig) -> RuleHit | None:
    if s.detection.object_type != "animal" or s.location != cfg.grain_zone:
        return None
    return RuleHit(5, "Animal in grain storage", Level.MEDIUM,
                   f"Animal in grain storage at {s.location}, {_hhmm(s.timestamp)}",
                   f"An animal was seen inside {s.location} at {_hhmm(s.timestamp)}.",
                   "Send a guard to remove the animal and check packaging for damage.",
                   s.timestamp, s.location, f"animal:{s.location}")


def rule7_repeat_vehicle(s: Sighting, cfg: RuleConfig) -> RuleHit | None:
    if s.detection.object_type != "vehicle" or not s.is_new_visit:
        return None
    if s.visit_no < cfg.repeat_visit_from:
        return None
    return RuleHit(7, "Repeat vehicle visit", Level.LOW,
                   f"{_who(s).capitalize()} at {s.location}: visit #{s.visit_no} today",
                   f"The {_who(s)} was already here at {s.previously_seen:%H:%M}; "
                   f"this is visit #{s.visit_no} today.",
                   "Check the delivery schedule. Repeat visits are not suspicious by themselves.",
                   s.timestamp, s.location, f"vehicle:{_who(s)}:{s.location}")


# --------------------------------------------------------------------------
# Rules about the DRONE itself (telemetry, one call per frame)
# --------------------------------------------------------------------------

def rule6_battery_low(p: ParsedObservation, cfg: RuleConfig) -> RuleHit | None:
    # No battery reading: the rule cannot be evaluated. That is NOT a "battery OK"
    # result; callers that can lack the reading (mission analysis) record rule 6 as
    # unavailable for the frame (see RULES_NEEDING_BATTERY).
    if p.battery_pct is None or p.battery_pct >= cfg.battery_low_pct:
        return None
    # Keep the source precision, but show a whole number the same whether it was
    # reported as 15 or stored as 15.0 (telemetry is stored as REAL).
    pct = int(p.battery_pct) if float(p.battery_pct).is_integer() else p.battery_pct
    return RuleHit(6, "Drone battery low", Level.MEDIUM,
                   f"Drone battery low ({pct}%), {_hhmm(p.timestamp)}",
                   f"Battery is {pct}%, below the {cfg.battery_low_pct}% limit.",
                   "Return the drone to the dock to charge now.",
                   p.timestamp, p.location, "drone_battery")


SIGHTING_RULES: list[SightingRule] = [
    rule1_smoke_or_fire, rule2_person_restricted_at_night,
    rule3_unknown_vehicle_after_hours, rule4_person_loitering_at_gate,
    rule5_animal_in_grain_storage, rule7_repeat_vehicle,
]
FRAME_RULES: list[FrameRule] = [rule6_battery_low]

# Rules that need the drone's battery reading. A frame without one cannot be
# evaluated by these rules (checked against the rule functions by tests).
RULES_NEEDING_BATTERY: frozenset[int] = frozenset({6})


@dataclass(frozen=True)
class RuleSpec:
    """What a rule is, for display: id, name, the level it raises and what it checks."""
    rule_id: int
    name: str
    level: Level
    checks: str


# Kept in step with the rule functions above by tests/unit/domain/test_rule_catalogue.py.
RULE_CATALOGUE: tuple[RuleSpec, ...] = (
    RuleSpec(1, "Smoke or fire", Level.CRITICAL, "Any smoke or fire detection, at any location"),
    RuleSpec(2, "Person in restricted area at night", Level.CRITICAL,
             "A person in a night-restricted location during night hours"),
    RuleSpec(3, "Unknown vehicle after hours", Level.HIGH, "An unidentified vehicle at night"),
    RuleSpec(4, "Person loitering near gate", Level.HIGH,
             "A person present at a gate longer than the loitering limit"),
    RuleSpec(5, "Animal in grain storage", Level.MEDIUM, "Any animal in the grain storage zone"),
    RuleSpec(6, "Drone battery low", Level.MEDIUM, "Reported battery below the low-battery threshold"),
    RuleSpec(7, "Repeat vehicle visit", Level.LOW, "The same vehicle returning on the same day"),
)


def evaluate(parsed: ParsedObservation, sightings: list[Sighting],
             cfg: RuleConfig = DEFAULT, frame_id: int | None = None) -> list[RuleHit]:
    """Run every rule on one frame. Returns the (possibly empty) list of hits.

    `frame_id` (from ObservationRepository.save_frame) is stamped on every hit as its evidence.
    """
    hits: list[RuleHit] = []
    for frame_rule in FRAME_RULES:
        hit = frame_rule(parsed, cfg)
        if hit:
            hits.append(hit)
    for index, s in enumerate(sightings):
        for rule in SIGHTING_RULES:
            hit = rule(s, cfg)
            if hit:
                hit.sighting_index = index
                hits.append(hit)
    if frame_id is not None:
        for h in hits:
            h.frame_id = frame_id
    return hits
