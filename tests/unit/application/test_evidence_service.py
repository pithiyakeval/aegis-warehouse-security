"""EvidenceService: the resolver never guesses, a dossier's allowed IDs are exactly the
IDs it shows, its fingerprint changes if and only if its content does, truncation is
flagged, review is read-only, and review writes need a stored incident."""
from datetime import datetime, timedelta
from typing import Any

import pytest

from aegis.application.evidence import (
    NOT_ANALYSED_NOTE,
    SIMULATED_PERCEPTION_NOTE,
    V1_NOTE,
    EvidenceService,
)
from aegis.application.incident_review import IncidentReviewService
from aegis.bootstrap.container import build_mission_analysis, build_video_intelligence
from aegis.core.exceptions import (
    AmbiguousEvidenceIdError,
    EvidenceNotFoundError,
    MissionNotFoundError,
    SessionScopedEvidenceError,
)
from aegis.domain.evidence import EventQuery, EvidenceKind, EvidenceScope, candidate_refs
from aegis.domain.incidents.review import ReviewStatus
from aegis.domain.video import VideoFrame, VideoMission
from aegis.infrastructure.database.sqlite.evidence_repository import SQLiteEvidenceRepository
from aegis.infrastructure.database.sqlite.incident_review_repository import SQLiteIncidentReviewRepository
from aegis.infrastructure.database.sqlite.video_repositories import (
    SQLiteCorrelationRepository,
    SQLiteMissionRepository,
    SQLiteTelemetryRepository,
    SQLiteVideoFrameRepository,
)

DEMO = "AEGIS-DEMO-001"
I1, I2, I3 = (f"{DEMO}-I00{n}" for n in (1, 2, 3))
EVIDENCE_KEYS = {"mission_id", "frame_id", "telemetry_id", "detection_id", "hit_id", "incident_id",
                 "notification_id", "audit_id", "evidence_hit_ids"}


def wire(store) -> EvidenceService:
    db = store._database
    return EvidenceService(SQLiteMissionRepository(db), SQLiteVideoFrameRepository(db),
                           SQLiteTelemetryRepository(db), SQLiteCorrelationRepository(db),
                           SQLiteEvidenceRepository(db), SQLiteIncidentReviewRepository(db))


def reviews_of(store, guarded=True) -> IncidentReviewService:
    db = store._database
    repo = SQLiteEvidenceRepository(db)
    check = (lambda ref: repo.exists(EvidenceKind.INCIDENT, ref)) if guarded else None
    return IncidentReviewService(SQLiteIncidentReviewRepository(db), incident_exists=check)


@pytest.fixture
def store():
    vi = build_video_intelligence(database_path=":memory:")
    vi.load_demo_mission()
    build_mission_analysis(vi).analyse(DEMO)
    yield vi
    vi.close()


@pytest.fixture
def service(store) -> EvidenceService:
    return wire(store)


def ids_shown(value: Any, key: str | None = None) -> set[str]:
    """Every evidence ID in a dumped structure, found by field name (not by the service)."""
    found: set[str] = set()
    if isinstance(value, dict):
        for k, v in value.items():
            if k != "allowed_ids":
                found |= ids_shown(v, k)
    elif isinstance(value, list):
        for v in value:
            found |= ids_shown(v, key)
    elif isinstance(value, str) and key in EVIDENCE_KEYS:
        found.add(value)
    return found


def audit_rows(store) -> int:
    return int(store._database.scalar("SELECT COUNT(*) FROM incident_audit"))


# ---- resolver ---------------------------------------------------------------

def test_every_id_in_a_dossier_and_the_timeline_resolves_to_its_own_kind(service):
    dossier = service.incident_dossier(I2)
    events = service.events(DEMO, limit=1000).items
    ids = set(dossier.allowed_ids) | {r for e in events for r in e.refs}
    for evidence_id in sorted(ids):
        item = service.resolve(evidence_id)
        assert item.evidence_id == evidence_id and item.scope is EvidenceScope.PERSISTED
        assert item.kind in {r.kind for r in candidate_refs(evidence_id)}
        assert item.mission_id == DEMO and evidence_id not in item.refs


def test_resolved_records_carry_their_links(service):
    hit = service.resolve(service.incident_dossier(I3).hits[0].hit_id)
    assert hit.kind is EvidenceKind.RULE_HIT and I3 in hit.refs and hit.record["rule_id"] == 6
    incident = service.resolve(I3)
    assert set(incident.record["evidence_hit_ids"]) <= set(incident.refs)
    assert incident.provenance is not None and incident.provenance.simulated_perception


def test_an_id_with_two_stored_readings_is_ambiguous_and_lists_both(store):
    db = store._database
    missions, frames = SQLiteMissionRepository(db), SQLiteVideoFrameRepository(db)
    t0 = datetime(2026, 12, 8, 1, 0)
    for mid in ("AB", "AB-F000001"):              # the second predates D10; stored directly
        missions.add(VideoMission(mission_id=mid, mission_name="x", source_id="c", drone_id="d",
                                  property_id="p", status="PROCESSING", started_at=t0))
    frames.add(VideoFrame(mission_id="AB", frame_number=1, timestamp=t0 + timedelta(seconds=1),
                          description="quiet", source_id="c"))
    with pytest.raises(AmbiguousEvidenceIdError) as err:
        wire(store).resolve("AB-F000001")
    assert set(err.value.candidates) == {("FRAME", "AB"), ("MISSION", "AB-F000001")}


def test_session_ids_are_reported_as_session_scoped(service):
    for evidence_id in ("OBS-3", "INC-1"):
        with pytest.raises(SessionScopedEvidenceError, match="not persisted evidence"):
            service.resolve(evidence_id)


@pytest.mark.parametrize("evidence_id", [f"{DEMO}-I009", f"{DEMO}-F000001-D09", "AUD-99", "not an id", ""])
def test_unknown_or_malformed_ids_are_not_found(service, evidence_id):
    with pytest.raises(EvidenceNotFoundError):
        service.resolve(evidence_id)


# ---- dossier ---------------------------------------------------------------

def test_allowed_ids_are_exactly_the_ids_the_dossier_shows(service, store):
    reviews_of(store).change_status(I2, ReviewStatus.ACKNOWLEDGED, "Asha")
    for incident_id in (I1, I2, I3):
        dossier = service.incident_dossier(incident_id)
        shown = ids_shown(dossier.model_dump(mode="json"))
        assert set(dossier.allowed_ids) == shown, incident_id
        assert len(dossier.allowed_ids) == len(set(dossier.allowed_ids))
    assert "AUD-1" in service.incident_dossier(I2).allowed_ids


def test_the_dossier_holds_the_incident_its_evidence_and_provenance(service):
    d = service.incident_dossier(I2)
    assert [h.hit_id for h in d.hits] == list(d.incident.evidence_hit_ids)
    assert [f.frame.frame_id for f in d.frames] == [h.frame_id for h in d.hits]
    assert all(f.analysed is not None and f.telemetry_link is not None for f in d.frames)
    assert d.provenance.simulated_perception and d.provenance.analysis_version == d.analysis.analysis_version
    assert SIMULATED_PERCEPTION_NOTE in d.limitations and not d.truncated


def test_the_fingerprint_changes_if_and_only_if_the_content_does(service, store):
    first = service.incident_dossier(I2)
    assert service.incident_dossier(I2).fingerprint == first.fingerprint          # deterministic
    reviews_of(store).add_note(I1, "Unrelated incident.", "Asha")
    assert service.incident_dossier(I2).fingerprint == first.fingerprint          # other incident: same
    reviews_of(store).add_note(I2, "Guard sent.", "Asha")
    assert service.incident_dossier(I2).fingerprint != first.fingerprint


def test_a_truncated_dossier_says_so_and_shows_only_what_it_cites(service):
    full = service.incident_dossier(I2)
    assert len(full.frames) == 2
    cut = service.incident_dossier(I2, max_frames=1)
    assert cut.truncated and len(cut.frames) == 1
    assert {h.frame_id for h in cut.hits} == {cut.frames[0].frame.frame_id}
    assert any("Only the first 1 of 2 evidence frames" in note for note in cut.limitations)
    assert set(cut.allowed_ids) == ids_shown(cut.model_dump(mode="json"))
    with pytest.raises(ValueError):
        service.incident_dossier(I2, max_frames=0)


def test_reading_a_dossier_writes_nothing(service, store):
    before = audit_rows(store)
    service.incident_dossier(I1)
    service.frame_evidence(service.incident_dossier(I1).hits[0].frame_id)
    assert audit_rows(store) == before and service.incident_dossier(I1).review.review.version == 0


def test_a_version_1_analysis_is_served_with_its_limitation(service, store):
    db = store._database
    with db.write() as tx:
        tx.execute("DELETE FROM incident_notifications")
        tx.execute("DELETE FROM rule_hit_basis")
        tx.execute("UPDATE mission_analyses SET analysis_version = 1")
    d = service.incident_dossier(I1)
    assert V1_NOTE in d.limitations and d.notifications == () and d.basis == ()
    assert not d.analysis.provenance_recorded


# ---- mission level, frames, events -----------------------------------------

def test_mission_evidence_states_what_is_missing(service, store):
    summary = service.mission_evidence(DEMO)
    assert summary.analysis is not None and summary.provenance.simulated_perception
    store.ingestion.create_mission(VideoMission(mission_id="MSN-NEW", mission_name="x", source_id="c",
                                                drone_id="d", property_id="p"))
    fresh = service.mission_evidence("MSN-NEW")
    assert fresh.analysis is None and NOT_ANALYSED_NOTE in fresh.limitations
    assert not fresh.provenance.simulated_perception
    with pytest.raises(MissionNotFoundError):
        service.mission_evidence("NOPE")


def test_incidents_list_with_their_review_status(service, store):
    reviews_of(store).change_status(I3, ReviewStatus.INVESTIGATING, "Asha")
    page = service.list_incidents(DEMO, limit=10)
    assert [(s.incident.incident_id, s.review_status) for s in page.items] == [
        (I1, ReviewStatus.NEW), (I2, ReviewStatus.NEW), (I3, ReviewStatus.INVESTIGATING)]


def test_frame_evidence_links_detections_hits_and_telemetry(service):
    hit = service.incident_dossier(I1).hits[0]
    fe = service.frame_evidence(hit.frame_id)
    assert hit.hit_id in fe.refs and I1 in fe.refs and fe.incident_of_hit == {hit.hit_id: I1}
    assert fe.record.detections[0].detection_id == f"{hit.frame_id}-D01"
    assert fe.record.telemetry_link is not None
    with pytest.raises(EvidenceNotFoundError):
        service.frame_evidence(f"{DEMO}-F999999")


def test_events_need_an_existing_mission(service):
    assert service.events(DEMO, EventQuery(), limit=5).total > 5
    with pytest.raises(MissionNotFoundError):
        service.events("NOPE")


# ---- review guard ---------------------------------------------------------

def test_a_review_needs_a_stored_incident_when_the_reference_is_an_incident_id(store):
    reviews = reviews_of(store)
    before = audit_rows(store)
    for write in (lambda r: r.change_status(f"{DEMO}-I009", ReviewStatus.ACKNOWLEDGED, "Asha"),
                  lambda r: r.assign(f"{DEMO}-I009", "Ravi", "Asha"),
                  lambda r: r.add_note(f"{DEMO}-I009", "Nothing here.", "Asha")):
        with pytest.raises(EvidenceNotFoundError, match="Nothing was written"):
            write(reviews)
    assert audit_rows(store) == before
    reviews.change_status(I1, ReviewStatus.ACKNOWLEDGED, "Asha")                  # a stored incident
    session_key = "person:Gate A@2026-12-07T00:30:00"                              # not an incident ID
    reviews.change_status(session_key, ReviewStatus.ACKNOWLEDGED, "Asha")
    assert audit_rows(store) == before + 2


def test_without_the_check_the_review_service_behaves_as_before(store):
    reviews_of(store, guarded=False).add_note(f"{DEMO}-I009", "Legacy behaviour.", "Asha")
    assert audit_rows(store) == 1


# ---- composition root -----------------------------------------------------

def test_the_container_builds_the_same_service(store):
    from aegis.bootstrap.container import build_evidence_service

    assert build_evidence_service(store).incident_dossier(I1).fingerprint == wire(store).incident_dossier(
        I1).fingerprint


def test_reviews_built_by_the_container_are_guarded(tmp_path):
    from aegis.bootstrap.container import build_incident_reviews

    reviews = build_incident_reviews(database_path=str(tmp_path / "r.db"))
    with pytest.raises(EvidenceNotFoundError):
        reviews.service.add_note(f"{DEMO}-I001", "No analysis exists yet.", "Asha")
    reviews.service.add_note("person:Gate A@2026-12-07T00:30:00", "Session key.", "Asha")
    reviews.close()
