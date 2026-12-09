"""Mission evidence-chain records: derived IDs, explicit missing data, and a self-checking analysis."""
import re
from datetime import datetime, timedelta

import pytest
from pydantic import ValidationError

from aegis.domain.incidents.records import (
    ALL_RULE_IDS,
    HIT_ID_PATTERN,
    INCIDENT_ID_PATTERN,
    AnalysedFrame,
    FrameEvaluation,
    MissionIncidentRecord,
    MissionSecurityAnalysis,
    RuleHitRecord,
    hit_id_for,
    incident_id_for,
    unavailable_rules,
)
from aegis.domain.security_rules.engine import RULE_CATALOGUE
from aegis.domain.security_rules.entities import Level

M = "M1"
T0 = datetime(2026, 12, 8, 0, 30)


def at(n: int) -> datetime:
    return T0 + timedelta(minutes=n)


def frame(n: int = 1, **change):
    data = dict(frame_id=f"{M}-F{n:06d}", mission_id=M, timestamp=at(n), location_id="Gate A",
                telemetry_quality="EXACT", telemetry_id=f"{M}-T{n:06d}", telemetry_offset_seconds=0.0,
                battery_pct=50.0, altitude_m=30.0, detections=[{"object_type": "person", "label": "person"}],
                unavailable_rules=[])
    data.update(change)
    return data


NO_LOCATION = dict(location_id=None, telemetry_quality="MISSING", telemetry_id=None,
                   telemetry_offset_seconds=None, battery_pct=None, altitude_m=None,
                   unavailable_rules=list(ALL_RULE_IDS))


def hit(n: int = 1, ordinal: int = 1, **change):
    data = dict(hit_id=f"{M}-F{n:06d}-H{ordinal:02d}", mission_id=M, frame_id=f"{M}-F{n:06d}",
                ordinal=ordinal, rule_id=2, rule_name="Person in restricted area at night",
                level=Level.CRITICAL, title="Person at Gate A, 00:31", reason="Seen at night.",
                recommendation="Send a guard to check.", timestamp=at(n), location="Gate A",
                incident_key="person:Gate A")
    data.update(change)
    return data


def incident(**change):
    data = dict(incident_id=f"{M}-I001", mission_id=M, ordinal=1, incident_key="person:Gate A",
                location="Gate A", level=Level.CRITICAL, title="Person at Gate A, 00:31", reason="r",
                recommendation="Send a guard to check.", opened_at=at(1), last_seen=at(1), auto_status="OPEN",
                closed_at=None, rule_ids=[2], evidence_hit_ids=[f"{M}-F000001-H01"])
    data.update(change)
    return data


def analysis(**change):
    data = dict(mission_id=M, analysis_version=1, config_fingerprint="a" * 64, evidence_fingerprint="b" * 64,
                reader="keyword", settings={"analysis_version": 1},
                frames=[frame(1), frame(2, **NO_LOCATION)], hits=[hit()], incidents=[incident()])
    data.update(change)
    return data


# ---------------------------------------------------------------- IDs
def test_ids_are_derived_from_frame_mission_and_order():
    assert hit_id_for("AEGIS-DEMO-001-F012811", 1) == "AEGIS-DEMO-001-F012811-H01"
    assert incident_id_for("AEGIS-DEMO-001", 3) == "AEGIS-DEMO-001-I003"
    assert hit_id_for("M-F000001", 100) == "M-F000001-H100"          # widths grow, never wrap
    assert incident_id_for("M", 1000) == "M-I1000"
    assert re.fullmatch(HIT_ID_PATTERN, hit_id_for("M-F000001", 7))
    assert re.fullmatch(INCIDENT_ID_PATTERN, incident_id_for("M", 7))


@pytest.mark.parametrize("make", [lambda: hit_id_for("M-F000001", 0), lambda: incident_id_for("M", 0)])
def test_ordinals_start_at_one(make):
    with pytest.raises(ValueError, match="starts at 1"):
        make()


def test_all_rule_ids_are_the_catalogue():
    assert ALL_RULE_IDS == tuple(sorted(s.rule_id for s in RULE_CATALOGUE)) == (1, 2, 3, 4, 5, 6, 7)


@pytest.mark.parametrize(("location", "battery", "expected"), [
    (True, True, ()),
    (True, False, (6,)),
    (False, True, ALL_RULE_IDS),
    (False, False, ALL_RULE_IDS),
])
def test_unavailable_rules_follow_what_the_frame_reported(location, battery, expected):
    assert unavailable_rules(location_reported=location, battery_known=battery) == expected


# ---------------------------------------------------------------- analysed frames
def test_frame_evaluation_is_explicit():
    complete = AnalysedFrame.model_validate(frame())
    partial = AnalysedFrame.model_validate(frame(telemetry_quality="MISSING", telemetry_id=None,
                                                 telemetry_offset_seconds=None, battery_pct=None,
                                                 altitude_m=None, unavailable_rules=[6]))
    skipped = AnalysedFrame.model_validate(frame(**NO_LOCATION))
    assert (complete.evaluation, partial.evaluation, skipped.evaluation) == (
        FrameEvaluation.COMPLETE, FrameEvaluation.PARTIAL, FrameEvaluation.NOT_EVALUATED)
    assert complete.limitations == ()
    assert "Battery rule (6) not evaluated." in partial.limitations
    assert any("Location not reported" in note for note in skipped.limitations)
    assert skipped.location_id is None                    # nothing stands in for the missing location


def test_approximate_telemetry_is_labelled_as_an_estimate():
    f = AnalysedFrame.model_validate(frame(telemetry_quality="APPROXIMATE", telemetry_offset_seconds=-4.0))
    assert f.evaluation is FrameEvaluation.COMPLETE
    assert f.limitations == ("Battery and altitude come from telemetry recorded -4s from the frame.",)


@pytest.mark.parametrize(("change", "message"), [
    (dict(frame_id="M10-F000001"), "is not a frame of mission"),
    (dict(frame_id="M1-F000001-F000002"), "is not a frame of mission"),
    (dict(telemetry_id="M2-T000001"), "is not telemetry of mission"),
    (dict(telemetry_quality="MISSING"), "present exactly when telemetry was matched"),
    (dict(telemetry_id=None, telemetry_offset_seconds=None), "present exactly when"),
    (dict(telemetry_offset_seconds=3.0), "EXACT telemetry match has a zero offset"),
    (dict(telemetry_quality="MISSING", telemetry_id=None, telemetry_offset_seconds=None),
     "battery and altitude can only come from matched telemetry"),
    (dict(location_id=None), "without a location cannot have any rule evaluated"),
    (dict(battery_pct=None), "without a battery reading cannot have the battery rule evaluated"),
    (dict(unavailable_rules=[6, 2]), "ascending and unique"),
    (dict(unavailable_rules=[99]), "known rule IDs"),
    (dict(battery_pct=101.0), "less than or equal to 100"),
])
def test_inconsistent_frames_are_rejected(change, message):
    with pytest.raises(ValidationError, match=message):
        AnalysedFrame.model_validate(frame(**change))


# ---------------------------------------------------------------- hits and incidents
@pytest.mark.parametrize(("change", "message"), [
    (dict(hit_id="M1-F000001-H02"), "does not match its frame and ordinal"),
    (dict(hit_id="M1-F000001-X01"), "should match pattern"),
    (dict(level=9), "Input should be 1, 2, 3 or 4"),
    (dict(ordinal=0), "greater than or equal to 1"),
    (dict(title=""), "at least 1 character"),
])
def test_malformed_rule_hits_are_rejected(change, message):
    with pytest.raises(ValidationError, match=message):
        RuleHitRecord.model_validate(hit(**change))


@pytest.mark.parametrize(("change", "message"), [
    (dict(incident_id="M1-I002"), "does not match its mission and ordinal"),
    (dict(incident_id="M1-INC1"), "should match pattern"),
    (dict(auto_status="CLOSED"), "close time exactly when it is CLOSED"),
    (dict(closed_at=at(5)), "close time exactly when it is CLOSED"),
    (dict(auto_status="CLOSED", closed_at=at(0)), "cannot close before it was last seen"),
    (dict(last_seen=at(0)), "last seen before it opened"),
    (dict(rule_ids=[4, 2]), "ascending and unique"),
    (dict(rule_ids=[]), "at least 1 item"),
    (dict(evidence_hit_ids=[]), "at least 1 item"),
    (dict(level="SEVERE"), "Input should be 1, 2, 3 or 4"),
])
def test_malformed_incidents_are_rejected(change, message):
    with pytest.raises(ValidationError, match=message):
        MissionIncidentRecord.model_validate(incident(**change))


# ---------------------------------------------------------------- the whole analysis
def test_a_consistent_analysis_is_accepted():
    a = MissionSecurityAnalysis.model_validate(analysis())
    assert a.detection_count == 2
    assert [f.frame_id for f in a.frames_with(FrameEvaluation.NOT_EVALUATED)] == ["M1-F000002"]
    assert [h.hit_id for h in a.evidence_of("M1-I001")] == ["M1-F000001-H01"]
    assert a.evidence_of("M1-I999") == ()


def two_hit_analysis(**incident_change):
    """Frame 1 and frame 3 both fire rule 2; one incident holds both."""
    change = {"last_seen": at(3), "evidence_hit_ids": ["M1-F000001-H01", "M1-F000003-H01"], **incident_change}
    return analysis(frames=[frame(1), frame(2, **NO_LOCATION), frame(3)],
                    hits=[hit(1), hit(3)], incidents=[incident(**change)])


def test_multi_hit_incident_is_accepted():
    assert len(MissionSecurityAnalysis.model_validate(two_hit_analysis()).hits) == 2


@pytest.mark.parametrize(("data", "message"), [
    (analysis(frames=[frame(2, **NO_LOCATION), frame(1)]), "in time order"),
    (analysis(frames=[frame(1), frame(1)]), "each frame is analysed once"),
    (analysis(frames=[frame(1, mission_id="M2", frame_id="M2-F000001", telemetry_id="M2-T000001"),
                      frame(2, **NO_LOCATION)]), "belongs to the analysed mission"),
    (analysis(hits=[hit(2)], incidents=[incident(evidence_hit_ids=["M1-F000002-H01"])]),
     "rule 2 was unavailable for its frame"),
    (analysis(frames=[frame(1, battery_pct=None, unavailable_rules=[6]), frame(2, **NO_LOCATION)],
              hits=[hit(rule_id=6, incident_key="drone_battery", level=Level.MEDIUM)],
              incidents=[incident(incident_key="drone_battery", level=Level.MEDIUM, rule_ids=[6])]),
     "rule 6 was unavailable for its frame"),
    (analysis(hits=[hit(9)], incidents=[incident(evidence_hit_ids=["M1-F000009-H01"])]),
     "does not belong to an analysed frame"),
    (analysis(hits=[hit(location="Gate B")]), "does not match its frame's time and location"),
    (analysis(hits=[hit(timestamp=at(9))]), "does not match its frame's time and location"),
    (analysis(hits=[hit(ordinal=2)], incidents=[incident(evidence_hit_ids=["M1-F000001-H02"])]),
     "ordinals on a frame are 1, 2, 3"),
    (analysis(incidents=[]), "every rule hit is evidence of exactly one incident"),
    (analysis(incidents=[incident(), incident(incident_id="M1-I002", ordinal=2)]),
     "already evidence of another incident"),
    (analysis(incidents=[incident(incident_id="M1-I002", ordinal=2)]), "incident ordinals are 1, 2, 3"),
    (analysis(incidents=[incident(incident_key="person:Gate B")]), "different incident key"),
    (analysis(incidents=[incident(level=Level.HIGH)]), "level differs from its most serious evidence"),
    (analysis(incidents=[incident(rule_ids=[2, 4])]), "rule IDs differ from its evidence"),
    (two_hit_analysis(evidence_hit_ids=["M1-F000003-H01", "M1-F000001-H01"]), "not in time order"),
    (two_hit_analysis(last_seen=at(4)), "open/last-seen times differ from its evidence"),
    (analysis(config_fingerprint="not-a-hash"), "should match pattern"),
])
def test_an_inconsistent_evidence_chain_is_rejected(data, message):
    with pytest.raises(ValidationError, match=message):
        MissionSecurityAnalysis.model_validate(data)
