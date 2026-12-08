"""Telemetry validation and frame correlation (exact / approximate / missing)."""
from datetime import datetime, timedelta

import pytest
from pydantic import ValidationError

from aegis.domain.telemetry import CorrelationQuality, TelemetryRecord, correlate_telemetry

T0 = datetime(2026, 12, 6, 9, 0)
TOL = timedelta(seconds=10)


def tel(seq: int, at: datetime = T0, **overrides) -> TelemetryRecord:
    fields = {"mission_id": "MSN-001", "sequence": seq, "drone_id": "drone-01", "timestamp": at,
              "latitude": 18.52, "longitude": 73.85, "altitude_m": 40.0, "heading_deg": 90.0,
              "speed_mps": 4.5, "battery_pct": 82.0, "location_id": "Gate A"} | overrides
    return TelemetryRecord(**fields)


# ---- ingestion validation ----------------------------------------------------

def test_valid_record_has_a_stable_id_and_no_missing_fields():
    t = tel(3)
    assert t.telemetry_id == "MSN-001-T000003"
    assert t.has_position and t.missing_fields == ()


def test_missing_values_are_allowed_and_reported():
    t = tel(1, latitude=None, longitude=None, heading_deg=None, battery_pct=None, location_id="")
    assert not t.has_position and t.location_id is None
    assert t.missing_fields == ("latitude", "longitude", "heading_deg", "battery_pct")


@pytest.mark.parametrize("field, value", [
    ("latitude", 91), ("latitude", -90.5), ("longitude", 181),
    ("altitude_m", -1), ("heading_deg", 360), ("heading_deg", -0.1),
    ("speed_mps", -2), ("battery_pct", 100.5), ("battery_pct", -1),
    ("battery_pct", float("nan")), ("altitude_m", float("inf")),
    ("sequence", 0),
])
def test_invalid_values_are_rejected(field, value):
    with pytest.raises(ValidationError):
        tel(1, **{field: value})


def test_half_a_position_is_rejected():
    with pytest.raises(ValidationError, match="supplied together"):
        tel(1, longitude=None)


# ---- correlation -------------------------------------------------------------

def test_exact_match():
    c = correlate_telemetry("MSN-001", T0, "Gate A", [tel(1, T0 - timedelta(seconds=5)), tel(2, T0)], TOL)
    assert c.quality is CorrelationQuality.EXACT
    assert c.telemetry_id == "MSN-001-T000002" and c.offset_seconds == 0 and not c.location_conflict


def test_nearest_within_tolerance_is_approximate_and_says_so():
    c = correlate_telemetry("MSN-001", T0, None, [tel(1, T0 - timedelta(seconds=8)),
                                                  tel(2, T0 + timedelta(seconds=3))], TOL)
    assert c.quality is CorrelationQuality.APPROXIMATE
    assert c.telemetry_id == "MSN-001-T000002" and c.offset_seconds == 3
    assert "approximate" in c.note


def test_tolerance_boundary_is_inclusive():
    c = correlate_telemetry("MSN-001", T0, None, [tel(1, T0 + TOL)], TOL)
    assert c.quality is CorrelationQuality.APPROXIMATE


def test_nothing_within_tolerance_is_missing_not_guessed():
    c = correlate_telemetry("MSN-001", T0, None, [tel(1, T0 - timedelta(seconds=11))], TOL)
    assert c.quality is CorrelationQuality.MISSING and c.telemetry is None and c.offset_seconds is None
    assert "11s away" in c.note and "unknown" in c.note


def test_no_telemetry_at_all_is_missing():
    c = correlate_telemetry("MSN-001", T0, None, [], TOL)
    assert c.quality is CorrelationQuality.MISSING and "No telemetry" in c.note


def test_other_missions_are_ignored():
    c = correlate_telemetry("MSN-001", T0, None, [tel(1, T0, mission_id="MSN-002")], TOL)
    assert c.quality is CorrelationQuality.MISSING


def test_equal_distance_tie_goes_to_the_earlier_record():
    records = [tel(2, T0 + timedelta(seconds=4)), tel(1, T0 - timedelta(seconds=4))]
    assert correlate_telemetry("MSN-001", T0, None, records, TOL).telemetry_id == "MSN-001-T000001"


def test_location_disagreement_is_flagged_not_resolved():
    c = correlate_telemetry("MSN-001", T0, "Zone C", [tel(1, T0, location_id="Gate A")], TOL)
    assert c.quality is CorrelationQuality.EXACT and c.location_conflict
    assert "Frame says Zone C, telemetry says Gate A" in c.note


def test_negative_tolerance_is_a_programming_error():
    with pytest.raises(ValueError):
        correlate_telemetry("MSN-001", T0, None, [], timedelta(seconds=-1))
