"""Settings and evidence fingerprints: deterministic, and sensitive to everything that can change a result."""
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from aegis.application.mission_analysis import (
    ANALYSIS_VERSION,
    AnalysisSettings,
    canonical_json,
    evidence_fingerprint,
    stale_correlations,
)
from aegis.domain.security_rules.entities import RuleConfig
from aegis.domain.telemetry import (
    CorrelationQuality,
    FrameTelemetryLink,
    TelemetryRecord,
    correlate_telemetry,
)
from aegis.domain.video import VideoFrame, VideoMission

T0 = datetime(2026, 12, 8, 0, 30)
TOLERANCE = timedelta(seconds=10)


def test_canonical_json_is_order_independent_and_strict():
    assert canonical_json({"b": 1, "a": [2, {"d": 3, "c": 4}]}) == '{"a":[2,{"c":4,"d":3}],"b":1}'
    with pytest.raises(ValueError):
        canonical_json({"x": float("nan")})


# ---------------------------------------------------------------- settings
def test_settings_fingerprint_is_stable_and_covers_the_version():
    a, b = AnalysisSettings(), AnalysisSettings()
    assert a.fingerprint() == b.fingerprint() and len(a.fingerprint()) == 64
    assert a.as_dict()["analysis_version"] == ANALYSIS_VERSION
    assert a.as_dict()["rule_config"]["restricted_at_night"] == ["Gate A", "Zone C"]     # JSON-safe


@pytest.mark.parametrize(("field", "value"), [
    ("night_start_hour", 21), ("night_end_hour", 6), ("restricted_at_night", ("Gate A",)),
    ("gates", ("Gate A",)), ("grain_zone", "Zone D"), ("loiter_minutes", 6), ("battery_low_pct", 25),
    ("repeat_visit_from", 3),
])
def test_every_rule_threshold_changes_the_settings_fingerprint(field, value):
    changed = AnalysisSettings(rule_config=replace(RuleConfig(), **{field: value}))
    assert changed.fingerprint() != AnalysisSettings().fingerprint()


@pytest.mark.parametrize("change", [
    {"reader": "vision"}, {"close_after_minutes": 11}, {"hazard_close_after_minutes": 61},
    {"visit_gap_minutes": 31},
])
def test_reader_incident_and_memory_settings_change_the_fingerprint(change):
    assert replace(AnalysisSettings(), **change).fingerprint() != AnalysisSettings().fingerprint()


# ---------------------------------------------------------------- evidence
def mission(**change) -> VideoMission:
    data = dict(mission_id="M1", mission_name="Night patrol", source_id="cam-1", drone_id="d1",
                property_id="p1", status="COMPLETED", started_at=T0, ended_at=T0 + timedelta(hours=1),
                frame_count=1)
    data.update(change)
    return VideoMission.model_validate(data)


def frame(**change) -> VideoFrame:
    data = dict(mission_id="M1", frame_number=1, timestamp=T0 + timedelta(minutes=1),
                description="An unknown vehicle at the gate.", source_id="cam-1", location_id="Gate A")
    data.update(change)
    return VideoFrame.model_validate(data)


def telemetry(**change) -> TelemetryRecord:
    data = dict(mission_id="M1", sequence=1, drone_id="d1", timestamp=T0 + timedelta(minutes=1, seconds=2),
                battery_pct=55.5, altitude_m=30.0, location_id="Gate A")
    data.update(change)
    return TelemetryRecord.model_validate(data)


def link(f: VideoFrame, records=None, tolerance=TOLERANCE, correlated_at=None) -> FrameTelemetryLink:
    records = [telemetry()] if records is None else records
    return FrameTelemetryLink(f.frame_id, "M1", correlate_telemetry("M1", f.timestamp, f.location_id, records,
                                                                    tolerance),
                              tolerance.total_seconds(), correlated_at)


def fingerprint(m=None, f=None, records=None, tolerance=TOLERANCE, correlated_at=None, extra=()) -> str:
    """`records` are correlated; `extra` is stored telemetry the correlation never saw."""
    f = f or frame()
    records = [telemetry()] if records is None else records
    return evidence_fingerprint(m or mission(), [(f, link(f, records, tolerance, correlated_at))],
                                [*records, *extra])


BASE = fingerprint()


def test_evidence_fingerprint_is_deterministic():
    assert fingerprint() == BASE and len(BASE) == 64


def test_rerunning_an_identical_correlation_is_not_a_change():
    assert fingerprint(correlated_at=datetime(2030, 1, 1, tzinfo=UTC)) == BASE


@pytest.mark.parametrize("variant", [
    pytest.param(lambda: fingerprint(f=frame(description="A known vehicle at the gate.")), id="description"),
    pytest.param(lambda: fingerprint(f=frame(location_id="Gate B")), id="frame location"),
    pytest.param(lambda: fingerprint(f=frame(location_id=None)), id="location removed"),
    pytest.param(lambda: fingerprint(f=frame(timestamp=T0 + timedelta(minutes=1, seconds=1))),
                 id="frame time"),
    pytest.param(lambda: fingerprint(f=frame(metadata={"camera": "ir"})), id="frame metadata"),
    pytest.param(lambda: fingerprint(f=frame(image_reference="frames/0001.jpg")), id="image reference"),
    pytest.param(lambda: fingerprint(records=[telemetry(battery_pct=19.5)]), id="telemetry battery"),
    pytest.param(lambda: fingerprint(records=[telemetry(altitude_m=31.0)]), id="telemetry altitude"),
    pytest.param(lambda: fingerprint(records=[telemetry(battery_pct=None)]), id="battery dropped"),
    pytest.param(lambda: fingerprint(records=[telemetry(location_id="Gate B")]), id="telemetry location"),
    pytest.param(lambda: fingerprint(records=[telemetry(sequence=2)]), id="matched record"),
    pytest.param(lambda: fingerprint(records=[telemetry(timestamp=T0 + timedelta(minutes=1))]),
                 id="match quality EXACT"),
    pytest.param(lambda: fingerprint(records=[]), id="match quality MISSING"),
    pytest.param(lambda: fingerprint(tolerance=timedelta(seconds=30)), id="tolerance"),
    pytest.param(lambda: fingerprint(m=mission(mission_name="Renamed")), id="mission"),
])
def test_any_change_to_frames_telemetry_or_correlation_changes_the_evidence_fingerprint(variant):
    assert variant() != BASE


# D1: the fingerprint covers ALL of the mission's telemetry, not only matched records.
FAR_AWAY = telemetry(sequence=2, timestamp=T0 + timedelta(minutes=40), battery_pct=12.0)


def test_unmatched_telemetry_changes_the_evidence_fingerprint():
    assert fingerprint(extra=[FAR_AWAY]) != BASE


def test_telemetry_order_does_not_change_the_evidence_fingerprint():
    f = frame()
    records = [telemetry(), FAR_AWAY]
    inputs = [(f, link(f, records))]
    assert (evidence_fingerprint(mission(), inputs, records)
            == evidence_fingerprint(mission(), inputs, list(reversed(records))))


# ---------------------------------------------------------------- stale correlation (D1)
def test_a_current_correlation_is_not_stale():
    f = frame()
    assert stale_correlations("M1", [(f, link(f))], [telemetry()]) == []
    assert stale_correlations("M1", [(f, link(f))], [telemetry(), FAR_AWAY]) == []   # changes no match


def test_a_closer_record_stored_later_makes_the_correlation_stale():
    f = frame()
    closer = telemetry(sequence=2, timestamp=T0 + timedelta(minutes=1))          # exactly at the frame
    assert stale_correlations("M1", [(f, link(f))], [telemetry(), closer]) == [f.frame_id]


def test_an_equally_near_later_record_does_not_change_the_match():
    f = frame()
    tie = telemetry(sequence=2)               # same time as the matched record: the earlier one still wins
    assert stale_correlations("M1", [(f, link(f))], [telemetry(), tie]) == []


def test_telemetry_added_to_a_missing_frame_makes_the_correlation_stale():
    f = frame()
    missing = link(f, records=[])
    assert missing.quality is CorrelationQuality.MISSING
    assert stale_correlations("M1", [(f, missing)], []) == []
    assert stale_correlations("M1", [(f, missing)], [telemetry(battery_pct=12.0)]) == [f.frame_id]


def test_the_stored_tolerance_is_used_to_re_derive_the_match():
    f = frame()
    narrow = link(f, tolerance=timedelta(seconds=1))            # the record is 2 s away: MISSING at 1 s
    assert narrow.quality is CorrelationQuality.MISSING
    assert stale_correlations("M1", [(f, narrow)], [telemetry()]) == []        # re-derived at 1 s, not 10 s
