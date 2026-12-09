"""The evidence vocabulary: ID grammar, ambiguity-preserving parsing, provenance and
the derived event model."""
from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from aegis.domain.evidence import (
    DataSource,
    EventKind,
    EvidenceEvent,
    EvidenceKind,
    EvidenceScope,
    PerceptionModality,
    Provenance,
    audit_id_for,
    candidate_refs,
    detection_id_for,
    event_sort_key,
    notification_id_for,
    reserved_mission_id_reason,
)
from aegis.domain.incidents.records import hit_id_for, incident_id_for


def kinds(evidence_id: str) -> set[EvidenceKind]:
    return {ref.kind for ref in candidate_refs(evidence_id)}


# ---- ID construction agrees with the stored formats --------------------------

def test_derived_ids_follow_the_documented_grammar():
    assert detection_id_for("M1-F000003", 2) == "M1-F000003-D02"
    assert notification_id_for("M1-I001", 1) == "M1-I001-N01"
    assert audit_id_for(7) == "AUD-7"
    for bad in (lambda: detection_id_for("M1-F000003", 0), lambda: notification_id_for("M1-I001", 0),
                lambda: audit_id_for(0)):
        with pytest.raises(ValueError):
            bad()


def test_stage_a_ids_parse_as_their_own_kind():
    hit = hit_id_for("M1-F000003", 1)
    incident = incident_id_for("M1", 1)
    assert EvidenceKind.RULE_HIT in kinds(hit)
    assert EvidenceKind.INCIDENT in kinds(incident)


@pytest.mark.parametrize(("evidence_id", "kind", "mission", "parent", "ordinal"), [
    ("M1-F000003", EvidenceKind.FRAME, "M1", None, 3),
    ("M1-T000045", EvidenceKind.TELEMETRY, "M1", None, 45),
    ("M1-F000003-D02", EvidenceKind.DETECTION, "M1", "M1-F000003", 2),
    ("M1-F000003-H01", EvidenceKind.RULE_HIT, "M1", "M1-F000003", 1),
    ("M1-I002", EvidenceKind.INCIDENT, "M1", None, 2),
    ("M1-I002-N03", EvidenceKind.NOTIFICATION, "M1", "M1-I002", 3),
])
def test_each_persisted_kind_is_parsed_with_its_parent(evidence_id, kind, mission, parent, ordinal):
    ref = next(r for r in candidate_refs(evidence_id) if r.kind is kind)
    assert (ref.mission_id, ref.parent_id, ref.ordinal, ref.scope) == (mission, parent, ordinal,
                                                                       EvidenceScope.PERSISTED)


def test_session_ids_are_session_scoped_never_persisted():
    for evidence_id, kind in (("OBS-4", EvidenceKind.SESSION_OBSERVATION),
                              ("INC-2", EvidenceKind.SESSION_INCIDENT)):
        refs = {r.kind: r for r in candidate_refs(evidence_id)}
        assert refs[kind].scope is EvidenceScope.SESSION
        assert refs[EvidenceKind.MISSION].scope is EvidenceScope.PERSISTED   # also a valid mission ID


def test_audit_ids_are_persisted():
    ref = next(r for r in candidate_refs("AUD-3") if r.kind is EvidenceKind.AUDIT)
    assert (ref.scope, ref.ordinal, ref.mission_id) == (EvidenceScope.PERSISTED, 3, None)


# ---- parsing never guesses -------------------------------------------------

def test_an_id_that_could_be_a_mission_or_a_frame_returns_both_readings():
    # "AB-F000001" is a valid mission ID AND frame 1 of mission "AB".
    assert kinds("AB-F000001") == {EvidenceKind.FRAME, EvidenceKind.MISSION}


def test_nested_ambiguity_is_reported_in_full():
    # Hit 1 of frame "X-F000001" (mission "X"), or a mission whose whole ID is this text.
    refs = candidate_refs("X-F000001-H01")
    assert {r.kind for r in refs} == {EvidenceKind.RULE_HIT, EvidenceKind.MISSION}
    assert next(r for r in refs if r.kind is EvidenceKind.RULE_HIT).mission_id == "X"


@pytest.mark.parametrize("evidence_id", ["", " M1", "M1 ", "-F000001", "M1/F1", "x" * 121, "M1-F1é"])
def test_malformed_ids_have_no_reading(evidence_id):
    assert candidate_refs(evidence_id) == ()


def test_a_frame_number_needs_six_digits_and_an_incident_three():
    assert kinds("M1-F12") == {EvidenceKind.MISSION}
    assert kinds("M1-I01") == {EvidenceKind.MISSION}


def test_a_mission_part_longer_than_a_mission_id_is_not_a_frame():
    long_mission = "M" * 65
    assert kinds(f"{long_mission}-F000001") == set()


# ---- D10: new mission IDs may not look like evidence IDs --------------------

@pytest.mark.parametrize("mission_id", ["AB-F000001", "AB-T1", "AB-D02", "AB-H01", "AB-I001", "AB-N1",
                                        "OBS-1", "INC-12", "AUD-3"])
def test_reserved_mission_ids_are_explained(mission_id):
    assert reserved_mission_id_reason(mission_id)


@pytest.mark.parametrize("mission_id", ["AEGIS-DEMO-001", "MSN-2026-12-09-01", "AB-F", "AB-Fx1", "OBS-A",
                                        "OBSERVER-1", "AB-I001x", "AUD"])
def test_ordinary_mission_ids_are_allowed(mission_id):
    assert reserved_mission_id_reason(mission_id) is None


# ---- provenance ------------------------------------------------------------

def test_text_perception_is_labelled_simulated():
    p = Provenance(source=DataSource.SIMULATED, perception_modality=PerceptionModality.TEXT_DESCRIPTION,
                   perception_method="keyword", producer="mission-analysis", analysis_version=2)
    assert p.simulated_perception is True
    recorded = p.model_copy(update={"source": DataSource.RECORDED})
    assert recorded.simulated_perception is True      # recorded footage, still read from text


def test_provenance_without_perception_is_not_simulated_perception():
    p = Provenance(source=DataSource.RECORDED, producer="video-ingestion")
    assert p.simulated_perception is False


def test_perception_modality_and_method_come_together():
    with pytest.raises(ValidationError):
        Provenance(source=DataSource.SIMULATED, perception_modality=PerceptionModality.TEXT_DESCRIPTION,
                   producer="x")
    with pytest.raises(ValidationError):
        Provenance(source=DataSource.SIMULATED, perception_method="keyword", producer="x")


# ---- derived events --------------------------------------------------------

def ev(kind: EventKind, occurred: datetime | None, subject: str = "M1-F000001", *, recorded=None, seq=0):
    return EvidenceEvent(event_id=f"{kind}:{subject}:{seq}", kind=kind, occurred_at=occurred,
                         recorded_at=recorded, sequence=seq, mission_id="M1", subject_id=subject,
                         refs=(subject,), summary="s")


def test_events_sort_by_site_time_then_cause_before_effect_then_review_actions():
    t = datetime(2026, 12, 8, 0, 30)
    review = ev(EventKind.REVIEW_ACTION, None, "AUD-1", recorded=datetime(2026, 12, 7, 1, tzinfo=UTC))
    later = ev(EventKind.FRAME, datetime(2026, 12, 8, 0, 31))
    opened = ev(EventKind.INCIDENT_OPENED, t, "M1-I001")
    hit = ev(EventKind.RULE_HIT, t, "M1-F000001-H01")
    frame = ev(EventKind.FRAME, t)
    ordered = sorted([review, later, opened, hit, frame], key=event_sort_key)
    assert ordered == [frame, hit, opened, later, review]


def test_event_times_are_validated():
    t = datetime(2026, 12, 8, 0, 30)
    with pytest.raises(ValidationError):            # site time must be naive
        ev(EventKind.FRAME, t.replace(tzinfo=UTC))
    with pytest.raises(ValidationError):            # system time must carry its offset
        ev(EventKind.FRAME, t, recorded=t)
    with pytest.raises(ValidationError):            # only review actions lack a site time
        ev(EventKind.FRAME, None, recorded=datetime(2026, 12, 8, tzinfo=UTC))
    with pytest.raises(ValidationError):            # ... and then they need a system time
        ev(EventKind.REVIEW_ACTION, None, "AUD-1")


def test_an_event_cites_its_subject():
    with pytest.raises(ValidationError):
        EvidenceEvent(event_id="e", kind=EventKind.FRAME, occurred_at=datetime(2026, 12, 8), mission_id="M1",
                      subject_id="M1-F000001", refs=("M1-T000001",), summary="s")
