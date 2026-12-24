"""Schema v5 (evidence provenance) and the verified pre-upgrade backup (D9).

A populated v4 file (legacy observations, the demo mission, a review with note and
audit trail, and a stored Stage A analysis) must upgrade to v5 keeping every row;
before it does, a verified copy of the v4 file is written next to it.
"""
import re
import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

import pytest

from aegis.core.exceptions import DatabaseSchemaError
from aegis.infrastructure.database.sqlite import backup as backup_module
from aegis.infrastructure.database.sqlite.backup import table_digests
from aegis.infrastructure.database.sqlite.database import SQLiteDatabase
from aegis.infrastructure.database.sqlite.observation_repository import SQLiteObservationRepository
from aegis.infrastructure.database.sqlite.schema import (
    LATEST_VERSION,
    MIGRATIONS,
    V5_TABLES,
    initialise,
    schema_version,
)

REVIEWED = "person:Gate A@2026-12-07T00:30:00"
BACKUP_NAME = re.compile(r"^(?P<stem>.+)\.pre-v(?P<v>\d+)-\d{8}T\d{6}Z(-\d+)?\.backup\.db$")


def downgrade_to_v4(path: str) -> None:
    """Remove what v5 and v6 added, leaving the file as v4 wrote it."""
    with closing(sqlite3.connect(path, isolation_level=None)) as c:
        for table in ("analyst_investigations", *V5_TABLES):
            c.execute(f"DROP TABLE {table}")
        c.execute("DROP INDEX idx_analysed_frames_frame_telemetry")
        c.execute("ALTER TABLE mission_analyses DROP COLUMN perception_modality")
        c.execute("UPDATE mission_analyses SET analysis_version = 1")     # what Stage A wrote
        c.execute("PRAGMA user_version = 4")


def populated_v4_file(path: str) -> None:
    from aegis.bootstrap.container import (
        build_incident_reviews,
        build_mission_analysis,
        build_pipeline,
        build_video_intelligence,
        demo_observations,
    )
    from aegis.domain.incidents.review import ReviewStatus

    store = build_video_intelligence(database_path=path)
    store.load_demo_mission()
    build_mission_analysis(store).analyse("AEGIS-DEMO-001")
    store.close()
    pipeline = build_pipeline(database_path=path)
    pipeline.run(demo_observations())
    pipeline.close()
    reviews = build_incident_reviews(database_path=path)
    reviews.service.change_status(REVIEWED, ReviewStatus.ACKNOWLEDGED, "Asha")
    reviews.service.add_note(REVIEWED, "Checked the gate camera.", "Asha")
    reviews.service.change_status("AEGIS-DEMO-001-I001", ReviewStatus.INVESTIGATING, "Asha")
    reviews.close()
    downgrade_to_v4(path)


def digests(path) -> dict[str, tuple[int, str]]:
    with closing(sqlite3.connect(path)) as c:
        return table_digests(c)


def version(path) -> int:
    with closing(sqlite3.connect(path)) as c:
        return schema_version(c)


def backups(directory: Path) -> list[Path]:
    return sorted(p for p in directory.iterdir() if p.name.endswith(".backup.db"))


def rows(path, sql: str) -> list[tuple]:
    with closing(sqlite3.connect(path)) as c:
        return c.execute(sql).fetchall()


@pytest.fixture
def v4(tmp_path) -> str:
    path = str(tmp_path / "aegis.db")
    populated_v4_file(path)
    assert version(path) == 4 and not backups(tmp_path)
    return path


# ---- the upgrade keeps every row ---------------------------------------------

def test_populated_v4_file_upgrades_to_latest_and_keeps_every_row(v4, tmp_path):
    before = digests(v4)
    populated = ("frames", "missions", "video_frames", "telemetry", "incident_reviews", "incident_notes",
                 "incident_audit", "mission_analyses", "rule_hits", "mission_incidents", "incident_evidence")
    assert all(before[t][0] for t in populated), "every older table holds rows, so the check means something"
    analyses_before = rows(v4, "SELECT * FROM mission_analyses")

    SQLiteDatabase(v4).close()

    assert version(v4) == LATEST_VERSION == 6
    after = digests(v4)
    changed = {t for t in before if before[t] != after[t]}
    assert changed == {"mission_analyses"}                       # only the added column differs
    assert {t: after[t] for t in V5_TABLES} == {t: (0, after[t][1]) for t in V5_TABLES}
    # every v4 analysis keeps its values and is labelled as text perception
    assert [r[:-1] for r in rows(v4, "SELECT * FROM mission_analyses")] == analyses_before
    assert rows(v4, "SELECT perception_modality FROM mission_analyses") == [("TEXT_DESCRIPTION",)]
    with closing(sqlite3.connect(v4)) as c:
        assert c.execute("PRAGMA foreign_key_check").fetchall() == []
        assert c.execute("PRAGMA integrity_check").fetchall() == [("ok",)]


def test_the_upgraded_file_still_serves_the_stored_analysis_and_reviews(v4):
    from aegis.bootstrap.container import (
        build_incident_reviews,
        build_mission_analysis,
        build_video_intelligence,
    )

    store = build_video_intelligence(database_path=v4)
    analysis = build_mission_analysis(store).get("AEGIS-DEMO-001")
    store.close()
    assert analysis is not None and [i.incident_id for i in analysis.incidents] == [
        "AEGIS-DEMO-001-I001", "AEGIS-DEMO-001-I002", "AEGIS-DEMO-001-I003"]
    reviews = build_incident_reviews(database_path=v4)
    assert reviews.service.review_of(REVIEWED).status.value == "ACKNOWLEDGED"
    reviews.close()


# ---- D9: a verified backup comes first ---------------------------------------

def test_a_verified_backup_of_the_v4_file_is_written_before_the_upgrade(v4, tmp_path):
    before = digests(v4)
    SQLiteDatabase(v4).close()

    (copy,) = backups(tmp_path)
    m = BACKUP_NAME.match(copy.name)
    assert m and m["stem"] == "aegis" and int(m["v"]) == LATEST_VERSION
    assert copy.suffix == ".db"                                   # covered by the *.db .gitignore rule
    assert version(copy) == 4 and digests(copy) == before         # the v4 file, exactly
    with closing(sqlite3.connect(copy)) as c:
        assert c.execute("PRAGMA integrity_check").fetchall() == [("ok",)]


def test_no_backup_when_nothing_is_upgraded(v4, tmp_path):
    SQLiteDatabase(v4).close()
    SQLiteDatabase(v4).close()
    SQLiteObservationRepository(v4).close()
    assert len(backups(tmp_path)) == 1


def test_no_backup_of_a_new_or_in_memory_database(tmp_path):
    SQLiteDatabase(str(tmp_path / "new.db")).close()
    SQLiteDatabase(":memory:").close()
    SQLiteObservationRepository().close()
    assert backups(tmp_path) == []


def test_the_legacy_connection_entry_point_also_backs_up(tmp_path):
    path = str(tmp_path / "old.db")
    with closing(sqlite3.connect(path, isolation_level=None)) as c:
        initialise(c, MIGRATIONS[:2])
        c.execute("INSERT INTO frames(ts, day, location, raw_text, reader) "
                  "VALUES ('2026-12-06T09:00:00', '2026-12-06', 'Gate B', 'A blue truck', 'keyword')")
    SQLiteObservationRepository(path).close()
    (copy,) = backups(tmp_path)
    assert version(copy) == 2 and version(path) == LATEST_VERSION


def test_a_backup_never_overwrites_an_earlier_one(tmp_path):
    now = datetime(2026, 12, 8, 1, 2, 3, tzinfo=UTC)
    first = backup_module.backup_path(tmp_path / "a.db", 5, now)
    assert first.name == "a.pre-v5-20261208T010203Z.backup.db"
    first.write_bytes(b"")
    second = backup_module.backup_path(tmp_path / "a.db", 5, now)
    assert second.name == "a.pre-v5-20261208T010203Z-2.backup.db"


# ---- no verified backup, no upgrade ------------------------------------------

def test_a_backup_that_does_not_match_refuses_the_upgrade(v4, tmp_path, monkeypatch):
    before = digests(v4)
    real = backup_module.table_digests
    calls = []

    def tampered(conn):
        calls.append(1)
        found = real(conn)
        if len(calls) == 2:                                       # the copy's digests
            found["incident_audit"] = (0, "0" * 64)
        return found

    monkeypatch.setattr(backup_module, "table_digests", tampered)
    with pytest.raises(DatabaseSchemaError, match=r"no verified backup.*incident_audit.*not modified"):
        SQLiteDatabase(v4)
    assert version(v4) == 4 and digests(v4) == before
    assert backups(tmp_path) == []                                # the bad copy was removed


def test_a_backup_that_cannot_be_written_refuses_the_upgrade(v4, tmp_path, monkeypatch):
    before = digests(v4)
    monkeypatch.setattr(backup_module, "backup_path",
                        lambda source, version, now: tmp_path / "missing-dir" / "x.backup.db")
    with pytest.raises(DatabaseSchemaError, match="refused: no verified backup"):
        SQLiteDatabase(v4)
    assert version(v4) == 4 and digests(v4) == before


def test_a_failed_v5_migration_leaves_the_v4_file_and_a_valid_backup(v4, tmp_path):
    before = digests(v4)
    real_v5 = MIGRATIONS[4][1]

    def v5_then_fail(conn):
        real_v5(conn)
        raise RuntimeError("disk full")

    db = sqlite3.connect(v4, isolation_level=None)
    with pytest.raises(RuntimeError, match="disk full"):
        initialise(db, (*MIGRATIONS[:4], (5, v5_then_fail)))
    db.close()
    assert version(v4) == 4 and digests(v4) == before
    (copy,) = backups(tmp_path)
    assert digests(copy) == before
    SQLiteDatabase(v4).close()                                    # the real migration still applies
    assert version(v4) == LATEST_VERSION


# ---- v5 constraints ----------------------------------------------------------

@pytest.fixture
def v5(v4) -> sqlite3.Connection:
    SQLiteDatabase(v4).close()
    c = sqlite3.connect(v4, isolation_level=None)
    c.execute("PRAGMA foreign_keys = ON")
    yield c
    c.close()


def evidence_of(c, incident_id) -> list[str]:
    sql = "SELECT hit_id FROM incident_evidence WHERE incident_id = ? ORDER BY ordinal"
    return [r[0] for r in c.execute(sql, (incident_id,))]


def notification(c, incident_id, ordinal, hit_id, frame_id=None, kind="NEW"):
    frame = frame_id or hit_id.rsplit("-H", 1)[0]
    c.execute("INSERT INTO incident_notifications VALUES (?, ?, 'AEGIS-DEMO-001', ?, ?, 'HIGH', 't', 'r',"
              " 'a', '2026-12-08T00:30:00.000000', ?, ?)",
              (f"{incident_id}-N{ordinal:02d}", incident_id, ordinal, kind, hit_id, frame))


def test_a_notification_must_cite_a_hit_of_its_own_incident(v5):
    i1, i2 = "AEGIS-DEMO-001-I001", "AEGIS-DEMO-001-I002"
    notification(v5, i1, 1, evidence_of(v5, i1)[0])                      # accepted
    with pytest.raises(sqlite3.IntegrityError):
        notification(v5, i1, 2, evidence_of(v5, i2)[0])                  # another incident's hit
    with pytest.raises(sqlite3.IntegrityError):
        notification(v5, i1, 3, evidence_of(v5, i1)[0], frame_id="AEGIS-DEMO-001-F000999")   # wrong frame
    with pytest.raises(sqlite3.IntegrityError):                          # ID must follow the grammar
        v5.execute("INSERT INTO incident_notifications SELECT 'X', incident_id, mission_id, 9, kind, level,"
                   " title, reason, recommendation, timestamp, hit_id, frame_id FROM incident_notifications")


def test_a_basis_item_must_cite_its_own_frame(v5):
    hit = evidence_of(v5, "AEGIS-DEMO-001-I001")[0]                     # a rule 3 (detection) hit
    frame = hit.rsplit("-H", 1)[0]
    insert = "INSERT INTO rule_hit_basis VALUES (?, ?, ?, ?, ?, ?, '{}')"
    v5.execute(insert, (hit, 1, "DETECTION", frame, 1, None))            # accepted
    with pytest.raises(sqlite3.IntegrityError):                          # no such detection
        v5.execute(insert, (hit, 2, "DETECTION", frame, 99, None))
    with pytest.raises(sqlite3.IntegrityError):                          # another frame
        v5.execute(insert, (hit, 3, "HISTORY", "AEGIS-DEMO-001-F000001", 1, None))
    with pytest.raises(sqlite3.IntegrityError):                          # telemetry needs its ID
        v5.execute(insert, (hit, 4, "TELEMETRY", frame, None, None))
    with pytest.raises(sqlite3.IntegrityError):                          # ... and the frame's own one
        v5.execute(insert, (hit, 5, "TELEMETRY", frame, None, "AEGIS-DEMO-001-T000001"))

def test_populated_v5_upgrade_preserves_rows_and_backups(v4, tmp_path):
    with closing(sqlite3.connect(v4, isolation_level=None)) as conn:
        initialise(conn, MIGRATIONS[:5])
    assert version(v4) == 5
    before = digests(v4)
    SQLiteDatabase(v4).close()
    SQLiteDatabase(v4).close()
    assert version(v4) == 6
    after = digests(v4)
    assert after.pop("analyst_investigations")[0] == 0
    assert after == before
    (snapshot,) = [p for p in backups(tmp_path) if version(p) == 5]
    assert digests(snapshot) == before
    with closing(sqlite3.connect(v4)) as conn:
        assert conn.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        assert not conn.execute("PRAGMA foreign_key_check").fetchall()
