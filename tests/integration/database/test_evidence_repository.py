"""SQLite evidence read side: paging bounds, the derived timeline (one UNION ALL query),
tie ordering, and source references on every event."""
from datetime import datetime

import pytest

from aegis.application.incident_review import IncidentReviewService
from aegis.bootstrap.container import build_mission_analysis, build_video_intelligence
from aegis.domain.evidence import EventKind, EventQuery, EvidenceKind, event_sort_key
from aegis.domain.incidents.records import IncidentAutoStatus
from aegis.domain.incidents.review import ReviewStatus
from aegis.domain.security_rules.entities import Level
from aegis.infrastructure.database.sqlite.evidence_repository import SQLiteEvidenceRepository
from aegis.infrastructure.database.sqlite.incident_review_repository import SQLiteIncidentReviewRepository

DEMO = "AEGIS-DEMO-001"
I1, I2, I3 = (f"{DEMO}-I00{n}" for n in (1, 2, 3))


@pytest.fixture
def store():
    vi = build_video_intelligence(database_path=":memory:")
    vi.load_demo_mission()
    build_mission_analysis(vi).analyse(DEMO)
    yield vi
    vi.close()


@pytest.fixture
def repo(store) -> SQLiteEvidenceRepository:
    return SQLiteEvidenceRepository(store._database)


def everything(repo, query=None):
    return repo.events(DEMO, query or EventQuery(), limit=1000).items


# ---- the derived timeline ---------------------------------------------------

def test_the_timeline_is_ordered_exactly_like_the_domain_sort_key(repo):
    events = everything(repo)
    assert list(events) == sorted(events, key=event_sort_key)
    assert events[0].kind is EventKind.MISSION_STARTED
    assert events[-1].kind is EventKind.MISSION_COMPLETED


def test_the_timeline_covers_every_stored_record_once(repo, store):
    events = everything(repo)
    by_kind: dict[EventKind, list[str]] = {}
    for e in events:
        by_kind.setdefault(e.kind, []).append(e.subject_id)
    assert len(by_kind[EventKind.FRAME]) == 24
    assert len(by_kind[EventKind.DETECTION]) == repo.analysis_header(DEMO).detection_count
    assert by_kind[EventKind.RULE_HIT] == [h.hit_id for h in repo.hits(mission_id=DEMO).items]
    assert by_kind[EventKind.INCIDENT_OPENED] == [I1, I2, I3]
    assert by_kind[EventKind.INCIDENT_CLOSED] == [I1]
    assert len({e.event_id for e in events}) == len(events)


def test_every_event_cites_its_subject_first_and_its_sources(repo):
    for e in everything(repo):
        assert e.refs[0] == e.subject_id and len(set(e.refs)) == len(e.refs)
        if e.kind is EventKind.RULE_HIT:
            hit = repo.hit(e.subject_id)
            assert hit.frame_id in e.refs and repo.incident_of_hit(hit.hit_id) in e.refs
        if e.kind is EventKind.DETECTION:
            assert e.refs[1] == e.subject_id.rsplit("-D", 1)[0]


def test_cause_comes_before_effect_at_the_same_instant(repo):
    events = everything(repo)
    at_open = [e.kind for e in events if e.occurred_at == datetime(2026, 12, 8, 0, 47, 0)]
    assert at_open.index(EventKind.FRAME) < at_open.index(EventKind.DETECTION) \
        < at_open.index(EventKind.RULE_HIT) < at_open.index(EventKind.INCIDENT_OPENED)
    at_close = [e.kind for e in events if e.occurred_at == datetime(2026, 12, 8, 0, 47, 30)]
    assert at_close[0] is EventKind.INCIDENT_CLOSED            # closed before the next frame is evaluated


def test_paging_slices_the_same_ordered_timeline(repo):
    full = everything(repo)
    pages = [repo.events(DEMO, EventQuery(), limit=7, offset=o) for o in range(0, len(full), 7)]
    assert [e for p in pages for e in p.items] == list(full)
    assert {p.total for p in pages} == {len(full)} and not pages[-1].has_more
    for bad in ((0, 0), (1001, 0), (10, -1)):
        with pytest.raises(ValueError):
            repo.events(DEMO, EventQuery(), *bad)


def test_filters_by_kind_and_site_time(repo):
    hits = everything(repo, EventQuery(kinds=frozenset({EventKind.RULE_HIT})))
    assert {e.kind for e in hits} == {EventKind.RULE_HIT} and len(hits) == 5
    window = EventQuery(start=datetime(2026, 12, 8, 0, 47), end=datetime(2026, 12, 8, 0, 48))
    events = everything(repo, window)
    assert events and all(window.start <= e.occurred_at < window.end for e in events)


def test_review_actions_are_events_ordered_by_system_time_after_site_events(repo, store):
    reviews = IncidentReviewService(SQLiteIncidentReviewRepository(store._database))
    reviews.change_status(I2, ReviewStatus.ACKNOWLEDGED, "Asha")
    reviews.add_note(I2, "Guard sent.", "Asha")
    events = everything(repo)
    actions = [e for e in events if e.kind is EventKind.REVIEW_ACTION]
    assert [e.subject_id for e in actions] == ["AUD-1", "AUD-2"]
    assert all(e.occurred_at is None and e.recorded_at is not None and e.provenance is None for e in actions)
    assert list(events[-2:]) == actions and all(I2 in e.refs for e in actions)
    # a site-time window has no system-time events
    assert not [e for e in everything(repo, EventQuery(start=datetime(2026, 1, 1))) if e.occurred_at is None]


def test_events_carry_provenance_that_labels_text_perception(repo):
    for e in everything(repo):
        assert e.provenance is not None and e.provenance.source.value == "SIMULATED"
        derived = e.kind in {EventKind.DETECTION, EventKind.RULE_HIT, EventKind.INCIDENT_OPENED,
                             EventKind.INCIDENT_CLOSED, EventKind.NOTIFICATION}
        assert e.provenance.simulated_perception is derived


def test_an_unknown_mission_has_no_events(repo):
    page = repo.events("NOPE", EventQuery(), limit=10)
    assert page.items == () and page.total == 0


# ---- incidents, hits, existence --------------------------------------------

def test_incidents_page_and_filter(repo):
    page = repo.incidents(DEMO, limit=2)
    assert [i.incident_id for i in page.items] == [I1, I2] and page.total == 3 and page.has_more
    assert [i.incident_id for i in repo.incidents(DEMO, min_level=Level.HIGH).items] == [I1, I2]
    closed = repo.incidents(DEMO, auto_status=IncidentAutoStatus.CLOSED).items
    assert [i.incident_id for i in closed] == [I1]


def test_hits_are_filtered_by_exactly_one_scope(repo):
    by_incident = repo.hits(incident_id=I2).items
    assert [h.hit_id for h in by_incident] == list(repo.incident(I2).evidence_hit_ids)
    frame = by_incident[0].frame_id
    assert [h.frame_id for h in repo.hits(frame_id=frame).items] == [frame]
    with pytest.raises(ValueError):
        repo.hits(mission_id=DEMO, frame_id=frame)
    with pytest.raises(ValueError):
        repo.hits()


@pytest.mark.parametrize(("kind", "evidence_id", "expected"), [
    (EvidenceKind.MISSION, DEMO, True), (EvidenceKind.FRAME, f"{DEMO}-F000001", True),
    (EvidenceKind.TELEMETRY, f"{DEMO}-T000001", True), (EvidenceKind.INCIDENT, I3, True),
    (EvidenceKind.INCIDENT, f"{DEMO}-I009", False), (EvidenceKind.FRAME, f"{DEMO}-F999999", False),
    (EvidenceKind.AUDIT, "AUD-1", False), (EvidenceKind.SESSION_OBSERVATION, "OBS-1", False),
])
def test_existence_by_kind(repo, kind, evidence_id, expected):
    assert repo.exists(kind, evidence_id) is expected
    assert (repo.mission_of(kind, evidence_id) == DEMO) is expected


def test_a_detection_exists_only_if_its_frame_has_that_many(repo):
    frame = repo.hits(incident_id=I1).items[0].frame_id
    assert repo.exists(EvidenceKind.DETECTION, f"{frame}-D01")
    assert not repo.exists(EvidenceKind.DETECTION, f"{frame}-D09")
