"""Why a rule fired, as data: the evidence a rule hit was decided on.

A rule hit already says WHAT fired (rule, level, title, reason). Its basis says
WHICH inputs it was decided on, so a reviewer (or, later, an explanation) can cite
them instead of re-deriving them:

    DETECTION   one detection of the frame (by its position in the frame) and the
                attributes the rule checked
    TELEMETRY   the drone reading the rule checked (rule 6: battery)
    HISTORY     facts that come from earlier frames, not this one: how long
                something has been present (rule 4) or which visit it is (rule 7)

Each item also records the thresholds the rule compared against, as configured
when it ran. Fact values are JSON scalars; times are naive site-local ISO text.
"""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from aegis.domain.observations import ParsedObservation
from aegis.domain.security_rules.entities import RuleConfig, RuleHit
from aegis.domain.sightings import Sighting

FactValue = str | int | float | bool | None


class BasisKind(StrEnum):
    DETECTION = "DETECTION"
    TELEMETRY = "TELEMETRY"
    HISTORY = "HISTORY"


@dataclass(frozen=True)
class BasisItem:
    kind: BasisKind
    detection_index: int | None          # 0-based position of the detection in its frame
    facts: tuple[tuple[str, FactValue], ...]   # (name, value), in a fixed order

    def facts_dict(self) -> dict[str, FactValue]:
        return dict(self.facts)


def _t(ts: datetime | None) -> str | None:
    return None if ts is None else ts.isoformat()


def _detection(index: int, s: Sighting, **extra: FactValue) -> BasisItem:
    d = s.detection
    facts: dict[str, FactValue] = {"object_type": d.object_type, "label": d.label, "colour": d.colour,
                                   "unidentified": d.unidentified, "location": s.location,
                                   "observed_at": _t(s.timestamp)}
    facts.update(extra)
    return BasisItem(BasisKind.DETECTION, index, tuple(facts.items()))


def _history(index: int, **facts: FactValue) -> BasisItem:
    return BasisItem(BasisKind.HISTORY, index, tuple(facts.items()))


# Which basis kinds each rule produces. Kept in step with the rules by tests.
BASIS_KINDS: dict[int, tuple[BasisKind, ...]] = {
    1: (BasisKind.DETECTION,), 2: (BasisKind.DETECTION,), 3: (BasisKind.DETECTION,),
    4: (BasisKind.DETECTION, BasisKind.HISTORY), 5: (BasisKind.DETECTION,),
    6: (BasisKind.TELEMETRY,), 7: (BasisKind.DETECTION, BasisKind.HISTORY),
}


def rule_basis(hit: RuleHit, parsed: ParsedObservation, sightings: Sequence[Sighting],
               cfg: RuleConfig) -> tuple[BasisItem, ...]:
    """The basis of one hit produced by `evaluate(parsed, sightings, cfg)`.

    Raises ValueError when the hit does not carry what its rule needs (a sighting
    rule without its sighting index, or rule 6 without a battery reading): the
    basis is then unknown and must not be invented.
    """
    if hit.rule_id == 6:
        if parsed.battery_pct is None:
            raise ValueError("a battery hit without a battery reading has no basis")
        return (BasisItem(BasisKind.TELEMETRY, None, (
            ("battery_pct", parsed.battery_pct), ("battery_low_pct", cfg.battery_low_pct),
            ("evaluated_at", _t(parsed.timestamp)))),)
    index = hit.sighting_index
    if index is None or not 0 <= index < len(sightings):
        raise ValueError(f"rule {hit.rule_id} hit has no valid sighting index ({index!r})")
    s = sightings[index]
    night: dict[str, FactValue] = {"night_start_hour": cfg.night_start_hour,
                                   "night_end_hour": cfg.night_end_hour}
    if hit.rule_id == 1:
        return (_detection(index, s, grain_zone=cfg.grain_zone),)
    if hit.rule_id == 2:
        return (_detection(index, s, **night),)
    if hit.rule_id == 3:
        return (_detection(index, s, **night),)
    if hit.rule_id == 4:
        return (_detection(index, s),
                _history(index, dwell_minutes=s.dwell_minutes, presence_start=_t(s.presence_start),
                         loiter_minutes=cfg.loiter_minutes))
    if hit.rule_id == 5:
        return (_detection(index, s, grain_zone=cfg.grain_zone),)
    if hit.rule_id == 7:
        return (_detection(index, s),
                _history(index, visit_no=s.visit_no, is_new_visit=s.is_new_visit,
                         visit_start=_t(s.visit_start), previously_seen=_t(s.previously_seen),
                         repeat_visit_from=cfg.repeat_visit_from))
    raise ValueError(f"no basis is defined for rule {hit.rule_id}")
