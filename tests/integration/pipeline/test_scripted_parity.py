"""D5: the scripted day stored as a simulated mission gives exactly what the dashboard's
session pipeline gives: 9 rule hits, 5 incidents, 6 notifications, with the same
rules, keys, levels, times, texts and recommendations, now with persisted IDs."""
import pytest

from aegis.application.mission_analysis import AnalysisOutcome
from aegis.application.video import IngestOutcome
from aegis.bootstrap.container import (
    SCRIPTED_MISSION_ID,
    build_evidence_service,
    build_mission_analysis,
    build_pipeline,
    build_video_intelligence,
)
from aegis.domain.evidence import EvidenceKind
from aegis.infrastructure.simulation.demo_scenario import build_day_story


@pytest.fixture
def session():
    pipeline = build_pipeline(database_path=":memory:")
    notes = pipeline.run(build_day_story())
    yield pipeline, notes
    pipeline.close()


@pytest.fixture
def store():
    vi = build_video_intelligence(database_path=":memory:")
    vi.load_scripted_mission()
    yield vi
    vi.close()


@pytest.fixture
def mission(store):
    return build_mission_analysis(store).analyse(SCRIPTED_MISSION_ID).analysis


def test_the_documented_counts(session, mission):
    pipeline, notes = session
    session_hits = [h for f in pipeline.frames for h in f.hits]
    assert (len(session_hits), len(pipeline.incidents.incidents), len(notes)) == (9, 5, 6)
    assert (len(mission.hits), len(mission.incidents), len(mission.notifications)) == (9, 5, 6)


def test_every_hit_matches_the_session(session, mission):
    pipeline, _ = session
    session_hits = [h for f in pipeline.frames for h in f.hits]
    fields = ("rule_id", "rule_name", "level", "title", "reason", "recommendation", "timestamp", "location",
              "incident_key")
    assert [tuple(getattr(h, f) for f in fields) for h in mission.hits] == \
        [tuple(getattr(h, f) for f in fields) for h in session_hits]


def test_every_incident_matches_the_session(session, mission):
    pipeline, _ = session
    got = [(i.ordinal, i.incident_key, i.location, i.level, i.title, i.reason, i.recommendation, i.opened_at,
            i.last_seen, i.auto_status.value.lower(), i.closed_at, set(i.rule_ids))
           for i in mission.incidents]
    want = [(i.id, i.key, i.location, i.level, i.title, i.reason, i.recommendation, i.opened_at, i.last_seen,
             i.status, i.closed_at, i.rules) for i in pipeline.incidents.incidents]
    assert got == want


def test_every_notification_matches_the_session(session, mission):
    _, notes = session
    by_order = sorted(mission.notifications, key=lambda n: (n.timestamp, n.incident_id))
    assert [(n.kind.value, n.level, n.title, n.reason, n.recommendation, n.timestamp) for n in by_order] == \
        [(n.kind, n.level, n.title, n.reason, n.recommendation, n.timestamp) for n in notes]


def test_the_import_is_explicit_idempotent_and_simulated(store):
    again = store.load_scripted_mission()
    assert again.mission_outcome is IngestOutcome.DUPLICATE
    assert again.frames[IngestOutcome.INSERTED] == 0 and again.telemetry.inserted == 0
    summary = store.queries.get_mission(SCRIPTED_MISSION_ID)
    assert summary.mission.simulated and summary.mission.frame_count == 11
    assert store.queries.list_missions().total == 1            # only what was explicitly loaded


def test_the_scripted_mission_is_analysed_once_and_citable(store, mission):
    assert build_mission_analysis(store).analyse(SCRIPTED_MISSION_ID).outcome is AnalysisOutcome.UNCHANGED
    service = build_evidence_service(store)
    for incident in mission.incidents:
        dossier = service.incident_dossier(incident.incident_id)
        for evidence_id in dossier.allowed_ids:
            assert service.resolve(evidence_id).mission_id == SCRIPTED_MISSION_ID
    assert service.resolve(SCRIPTED_MISSION_ID).kind is EvidenceKind.MISSION
    assert service.mission_evidence(SCRIPTED_MISSION_ID).provenance.simulated_perception
