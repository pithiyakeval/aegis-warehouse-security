"""EvidenceService.fleet_incidents: the batched read of every mission's incidents.

It must return exactly what the per-mission reads return, in a bounded number of
statements (the query budget the dashboard relies on), and write nothing.
"""
from collections import Counter

import pytest

from aegis.application.evidence import NOT_ANALYSED_NOTE
from aegis.application.incident_review import IncidentReviewService
from aegis.bootstrap.container import build_evidence_service, build_video_intelligence
from aegis.core.config import Settings
from aegis.domain.incidents.review import ReviewStatus
from aegis.domain.video import VideoMission
from aegis.infrastructure.database.sqlite.incident_review_repository import SQLiteIncidentReviewRepository
from aegis.infrastructure.database.sqlite.video_repositories import SQLiteMissionRepository

FLEET_STATEMENT_BUDGET = 8


class Counting:
    """Counts the statements a store's database runs (by their first SQL keyword)."""

    def __init__(self, db) -> None:
        self.calls: list[str] = []
        for name in ("query", "scalar", "execute", "executemany"):
            if hasattr(db, name):
                original = getattr(db, name)

                def wrapped(*args, _original=original, **kwargs):
                    self.calls.append(str(args[0]).split()[0].upper() if args else "?")
                    return _original(*args, **kwargs)

                setattr(db, name, wrapped)

    def reset(self) -> None:
        self.calls.clear()


@pytest.fixture
def store(fleet_database):
    vi = build_video_intelligence(Settings(), database_path=str(fleet_database))
    yield vi
    vi.close()


def test_the_batched_read_matches_the_per_mission_reads(store):
    service = build_evidence_service(store)
    fleet = service.fleet_incidents()
    assert len(fleet.missions) == fleet.mission_total == 13 and not fleet.truncated
    assert sum(len(m.incidents) for m in fleet.missions) == 50
    for row in fleet.missions:
        mid = row.mission.mission_id
        assert row.incidents == service.list_incidents(mid, limit=1000).items
        single = service.mission_evidence(mid)
        assert (row.mission, row.analysis, row.provenance, row.limitations) == (
            single.mission, single.analysis, single.provenance, single.limitations)


def test_the_batched_read_stays_within_its_statement_budget(store):
    counter = Counting(store._database)
    service = build_evidence_service(store)
    counter.reset()
    service.fleet_incidents()
    batched = len(counter.calls)
    assert batched <= FLEET_STATEMENT_BUDGET, counter.calls
    assert set(counter.calls) == {"SELECT"}                       # read-only

    counter.reset()
    for row in service.fleet_incidents().missions:                 # the per-mission path, for scale
        service.list_incidents(row.mission.mission_id, limit=1000)
        service.mission_evidence(row.mission.mission_id)
    assert len(counter.calls) - batched > 100


def test_review_status_comes_from_the_stored_reviews(store):
    service = build_evidence_service(store)
    first = service.fleet_incidents().missions[0]
    target = next(i for m in service.fleet_incidents().missions for i in m.incidents).incident.incident_id
    IncidentReviewService(SQLiteIncidentReviewRepository(store._database)).change_status(
        target, ReviewStatus.ACKNOWLEDGED, "Test operator")
    statuses = {i.incident.incident_id: i.review_status for m in service.fleet_incidents().missions
                for i in m.incidents}
    assert statuses[target] is ReviewStatus.ACKNOWLEDGED
    assert Counter(statuses.values())[ReviewStatus.NEW] == len(statuses) - 1
    assert first.mission.mission_id


def test_an_unanalysed_mission_is_listed_without_incidents(store):
    empty = VideoMission(mission_id="AEGIS-TEST-EMPTY", mission_name="Empty", source_id="t", drone_id="d",
                         property_id="p", simulated=True)
    SQLiteMissionRepository(store._database).add(empty)
    fleet = build_evidence_service(store).fleet_incidents()
    row = next(m for m in fleet.missions if m.mission.mission_id == "AEGIS-TEST-EMPTY")
    assert row.analysis is None and row.incidents == () and NOT_ANALYSED_NOTE in row.limitations


def test_a_capped_read_says_it_is_truncated(store):
    fleet = build_evidence_service(store).fleet_incidents(max_missions=5)
    assert len(fleet.missions) == 5 and fleet.mission_total == 13 and fleet.truncated
    with pytest.raises(ValueError):
        build_evidence_service(store).fleet_incidents(max_missions=0)


def test_batched_repository_reads_of_unknown_ids_are_empty(store):
    service = build_evidence_service(store)
    assert service._evidence.incidents_for_missions(["NOPE"]) == {"NOPE": ()}
    assert service._evidence.analysis_headers(["NOPE"]) == {}
    assert service._reviews.get_many(["NOPE"]) == {}
