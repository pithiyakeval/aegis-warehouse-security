"""Analysis version 2 (Phase 1.4): the demo mission's notifications and rule basis are
persisted, joined by foreign keys, idempotent, and labelled as text perception. A
stored version-1 analysis is served unchanged and never rewritten."""
import hashlib
import json
import sqlite3
from contextlib import closing

import pytest

from aegis.application.mission_analysis import ANALYSIS_VERSION, AnalysisOutcome, canonical_json
from aegis.bootstrap.container import build_mission_analysis, build_video_intelligence
from aegis.core.exceptions import ConflictingRecordError
from aegis.domain.evidence import PerceptionModality
from aegis.domain.incidents.records import NotificationKind
from aegis.domain.security_rules.basis import BASIS_KINDS, BasisKind

DEMO = "AEGIS-DEMO-001"


@pytest.fixture
def path(tmp_path) -> str:
    return str(tmp_path / "aegis.db")


@pytest.fixture
def analysed(path):
    store = build_video_intelligence(database_path=path)
    store.load_demo_mission()
    result = build_mission_analysis(store).analyse(DEMO)
    yield store, result
    store.close()


def rows(path, sql):
    with closing(sqlite3.connect(path)) as c:
        return c.execute(sql).fetchall()


def test_the_demo_analysis_is_version_2_and_labelled_as_text_perception(analysed):
    _, result = analysed
    a = result.analysis
    assert result.outcome is AnalysisOutcome.CREATED and a.analysis_version == ANALYSIS_VERSION == 2
    assert a.provenance_recorded and a.perception_modality is PerceptionModality.TEXT_DESCRIPTION
    assert [h.rule_id for h in a.hits] == [3, 2, 2, 6, 6]
    assert [i.incident_id for i in a.incidents] == [f"{DEMO}-I001", f"{DEMO}-I002", f"{DEMO}-I003"]


def test_each_incident_has_its_new_notification_written_from_its_first_hit(analysed):
    a = analysed[1].analysis
    assert [n.notification_id for n in a.notifications] == [f"{DEMO}-I00{n}-N01" for n in (1, 2, 3)]
    for incident in a.incidents:
        (note,) = a.notifications_of(incident.incident_id)
        first = a.evidence_of(incident.incident_id)[0]
        assert note.kind is NotificationKind.NEW and note.hit_id == first.hit_id
        assert (note.title, note.timestamp) == (first.title, incident.opened_at)


def test_every_hit_has_the_basis_its_rule_decides_on(analysed):
    a = analysed[1].analysis
    frames = {f.frame_id: f for f in a.frames}
    for hit in a.hits:
        items = a.basis_of(hit.hit_id)
        assert tuple(i.kind for i in items) == BASIS_KINDS[hit.rule_id]
        for item in items:
            if item.kind is BasisKind.TELEMETRY:
                assert item.telemetry_id == frames[hit.frame_id].telemetry_id
                assert item.facts["battery_pct"] == frames[hit.frame_id].battery_pct
            else:
                d = frames[hit.frame_id].detections[item.detection_ordinal - 1]
                assert item.facts["object_type"] == d.object_type


def test_notifications_and_basis_are_stored_and_joined_by_foreign_keys(analysed, path):
    assert rows(path, "SELECT COUNT(*) FROM incident_notifications") == [(3,)]
    assert rows(path, "SELECT COUNT(*) FROM rule_hit_basis") == [(5,)]
    assert rows(path, "SELECT perception_modality, analysis_version FROM mission_analyses") == [
        ("TEXT_DESCRIPTION", 2)]
    joined = rows(path, "SELECT COUNT(*) FROM incident_notifications n"
                        " JOIN incident_evidence e ON e.incident_id = n.incident_id AND e.hit_id = n.hit_id"
                        " JOIN rule_hits h ON h.hit_id = n.hit_id AND h.frame_id = n.frame_id")
    assert joined == [(3,)]
    with closing(sqlite3.connect(path)) as c:
        assert c.execute("PRAGMA foreign_key_check").fetchall() == []


def test_the_stored_analysis_reads_back_identically_and_rerunning_writes_nothing(analysed, path):
    store, result = analysed
    before = rows(path, "SELECT * FROM incident_notifications") + rows(path, "SELECT * FROM rule_hit_basis")
    again = build_mission_analysis(store).analyse(DEMO)
    assert again.outcome is AnalysisOutcome.UNCHANGED
    assert again.analysis.notifications == result.analysis.notifications
    assert again.analysis.basis == result.analysis.basis
    after = rows(path, "SELECT * FROM incident_notifications") + rows(path, "SELECT * FROM rule_hit_basis")
    assert after == before


def test_a_stored_version_1_analysis_is_served_and_never_rewritten(analysed, path):
    store, _ = analysed
    with closing(sqlite3.connect(path, isolation_level=None)) as c:   # what Stage A stored
        c.execute("DELETE FROM incident_notifications")
        c.execute("DELETE FROM rule_hit_basis")
        (settings,) = c.execute("SELECT settings FROM mission_analyses").fetchone()
        v1 = json.loads(settings) | {"analysis_version": 1}
        c.execute("UPDATE mission_analyses SET analysis_version = 1, settings = ?, config_fingerprint = ?",
                  (canonical_json(v1), hashlib.sha256(canonical_json(v1).encode()).hexdigest()))
    stored = build_mission_analysis(store).get(DEMO)
    assert stored is not None and stored.analysis_version == 1 and not stored.provenance_recorded
    assert stored.notifications == () and stored.basis == () and len(stored.incidents) == 3
    snapshot = rows(path, "SELECT * FROM mission_analyses")
    with pytest.raises(ConflictingRecordError, match="different analysis version and settings"):
        build_mission_analysis(store).analyse(DEMO)
    assert rows(path, "SELECT * FROM mission_analyses") == snapshot
