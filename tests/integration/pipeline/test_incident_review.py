"""Incident review: lifecycle rules, persistence, optimistic concurrency, audit trail."""
from datetime import UTC, datetime

import pytest

from aegis.application.incident_review import IncidentReviewService
from aegis.bootstrap.container import build_demo_pipeline, build_incident_reviews, demo_observations
from aegis.core.exceptions import ConcurrentUpdateError, InvalidInputError, InvalidStateTransitionError
from aegis.domain.incidents.review import (
    AuditAction,
    ReviewStatus,
    allowed_next,
    check_review_transition,
    incident_reference,
)
from aegis.infrastructure.database.sqlite.database import SQLiteDatabase
from aegis.infrastructure.database.sqlite.incident_review_repository import SQLiteIncidentReviewRepository

REF = "person:Gate A@2026-12-07T00:30:00"


@pytest.fixture
def service() -> IncidentReviewService:
    clock = iter(datetime(2026, 12, 8, 6, 0, s, tzinfo=UTC) for s in range(60))
    database = SQLiteDatabase(":memory:", clock=lambda: next(clock))
    return IncidentReviewService(SQLiteIncidentReviewRepository(database))


# ---- domain ----------------------------------------------------------------

def test_transitions_allow_the_review_path_and_reopening_only_into_investigation():
    assert allowed_next(ReviewStatus.NEW) == (ReviewStatus.ACKNOWLEDGED, ReviewStatus.INVESTIGATING,
                                              ReviewStatus.FALSE_ALARM)
    assert allowed_next(ReviewStatus.RESOLVED) == (ReviewStatus.INVESTIGATING,)
    with pytest.raises(InvalidStateTransitionError):
        check_review_transition(REF, ReviewStatus.NEW, ReviewStatus.RESOLVED)      # must be looked at first
    with pytest.raises(InvalidStateTransitionError):
        check_review_transition(REF, ReviewStatus.RESOLVED, ReviewStatus.NEW)


def test_incident_reference_is_stable_across_replays():
    a, b = build_demo_pipeline(), build_demo_pipeline()
    a.run(demo_observations())
    b.run(demo_observations())
    assert [incident_reference(i) for i in a.incidents.incidents] == \
           [incident_reference(i) for i in b.incidents.incidents]
    assert len({incident_reference(i) for i in a.incidents.incidents}) == len(a.incidents.incidents)


# ---- service + SQLite ------------------------------------------------------

def test_an_unreviewed_incident_is_new_and_nothing_is_stored(service):
    assert service.review_of(REF).status is ReviewStatus.NEW
    assert service.record(REF).audit == () and sum(service.status_counts().values()) == 0


def test_status_change_is_persisted_with_its_audit_event(service):
    service.change_status(REF, ReviewStatus.ACKNOWLEDGED, "Asha", "seen on camera 2")
    service.change_status(REF, ReviewStatus.INVESTIGATING, "Asha")
    record = service.record(REF)
    assert record.review.status is ReviewStatus.INVESTIGATING and record.review.version == 2
    assert [(a.from_status, a.to_status) for a in record.audit] == [
        (ReviewStatus.NEW, ReviewStatus.ACKNOWLEDGED),
        (ReviewStatus.ACKNOWLEDGED, ReviewStatus.INVESTIGATING),
    ]
    assert "seen on camera 2" in record.audit[0].detail
    assert service.status_counts()[ReviewStatus.INVESTIGATING] == 1


def test_invalid_transition_writes_nothing(service):
    with pytest.raises(InvalidStateTransitionError):
        service.change_status(REF, ReviewStatus.RESOLVED, "Asha")
    assert service.record(REF).audit == ()


@pytest.mark.parametrize("actor", ["", "   ", "x" * 81])
def test_operator_name_is_required_and_bounded(service, actor):
    with pytest.raises(InvalidInputError):
        service.change_status(REF, ReviewStatus.ACKNOWLEDGED, actor)
    assert service.record(REF).audit == ()


def test_notes_are_validated_stored_and_audited(service):
    with pytest.raises(InvalidInputError, match="Note is required"):
        service.add_note(REF, "  ", "Asha")
    with pytest.raises(InvalidInputError, match="at most 2000"):
        service.add_note(REF, "x" * 2001, "Asha")
    service.add_note(REF, "Guard sent to Gate A", "Asha")
    record = service.record(REF)
    assert [n.text for n in record.notes] == ["Guard sent to Gate A"]
    assert [a.action for a in record.audit] == [AuditAction.NOTE_ADDED]
    assert record.review.status is ReviewStatus.NEW               # a note does not change status


def test_assignment_is_audited_and_a_repeat_is_refused(service):
    service.assign(REF, "Shift supervisor", "Asha")
    assert service.review_of(REF).assignee == "Shift supervisor"
    with pytest.raises(InvalidInputError, match="already assigned"):
        service.assign(REF, "Shift supervisor", "Asha")
    assert [a.detail for a in service.record(REF).audit] == ["Assigned to Shift supervisor"]


def test_stale_version_is_refused_and_nothing_written(service):
    repo = service._repo
    service.change_status(REF, ReviewStatus.ACKNOWLEDGED, "Asha")
    stale = repo.get(REF).model_copy(update={"version": 0})        # as loaded before the first change
    from aegis.domain.incidents.review import AuditEvent
    audit = AuditEvent(incident_reference=REF, action=AuditAction.ASSIGNED, actor="Ben", detail="x",
                       created_at=repo.now())
    with pytest.raises(ConcurrentUpdateError):
        repo.save(stale.model_copy(update={"assignee": "Ben"}), 0, audit)
    with pytest.raises(ConcurrentUpdateError):
        repo.save(stale.model_copy(update={"assignee": "Ben"}), 5, audit)
    assert repo.get(REF).assignee is None and len(repo.audit_trail(REF)) == 1


def test_reviews_survive_reopening_a_file_database(tmp_path):
    path = str(tmp_path / "reviews.db")
    first = build_incident_reviews(database_path=path)
    first.service.change_status(REF, ReviewStatus.FALSE_ALARM, "Asha", "it was a guard")
    first.close()
    second = build_incident_reviews(database_path=path)
    assert second.is_persistent
    assert second.service.review_of(REF).status is ReviewStatus.FALSE_ALARM
    assert [e.actor for e in second.service.recent_activity()] == ["Asha"]
    second.close()


def test_recent_activity_is_newest_first(service):
    service.add_note(REF, "first", "Asha")
    service.add_note("other@2026-12-07T01:00:00", "second", "Ben")
    assert [e.actor for e in service.recent_activity(5)] == ["Ben", "Asha"]
