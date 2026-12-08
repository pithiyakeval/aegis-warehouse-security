"""Versioned schema migrations (PRAGMA user_version): upgrade, repeatability, safety."""
import sqlite3
import threading
from contextlib import closing
from datetime import datetime

import pytest

from aegis.core.exceptions import DatabaseSchemaError
from aegis.domain.observations import Observation
from aegis.infrastructure.database.sqlite.database import SQLiteDatabase
from aegis.infrastructure.database.sqlite.observation_repository import SQLiteObservationRepository
from aegis.infrastructure.database.sqlite.schema import LATEST_VERSION, MIGRATIONS, initialise, schema_version
from aegis.infrastructure.perception.keyword_reader import read_observation

VIDEO_TABLES = {"missions", "video_frames", "telemetry", "frame_telemetry"}
REVIEW_TABLES = {"incident_reviews", "incident_notes", "incident_audit"}

# The schema the app wrote before Stage 3 (unversioned, user_version = 0).
PRE_STAGE3 = """
CREATE TABLE frames (id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT NOT NULL, day TEXT NOT NULL,
    location TEXT NOT NULL, altitude_m REAL, battery_pct INTEGER, raw_text TEXT NOT NULL,
    reader TEXT NOT NULL);
CREATE TABLE detections (id INTEGER PRIMARY KEY AUTOINCREMENT,
    frame_id INTEGER NOT NULL REFERENCES frames(id), ts TEXT NOT NULL, day TEXT NOT NULL,
    location TEXT NOT NULL, object_type TEXT NOT NULL, label TEXT NOT NULL, colour TEXT, activity TEXT,
    unidentified INTEGER NOT NULL DEFAULT 0, entity_key TEXT NOT NULL, visit_no INTEGER NOT NULL,
    visit_start TEXT NOT NULL, presence_start TEXT);
CREATE INDEX idx_frames_ts ON frames(ts);
INSERT INTO frames VALUES (1, '2026-12-06T09:00:00', '2026-12-06', 'Gate B', 20, 95,
    'A blue truck entering', 'keyword');
INSERT INTO detections VALUES (1, 1, '2026-12-06T09:00:00', '2026-12-06', 'Gate B', 'vehicle', 'truck',
    'blue', 'entering', 0, 'vehicle:truck:blue', 1, '2026-12-06T09:00:00', '2026-12-06T09:00:00');
"""


def tables(path) -> set[str]:
    with closing(sqlite3.connect(path)) as c:
        return {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def version(path) -> int:
    with closing(sqlite3.connect(path)) as c:
        return schema_version(c)


def test_new_database_is_created_at_the_latest_version(tmp_path):
    path = tmp_path / "new.db"
    SQLiteDatabase(str(path)).close()
    assert version(path) == 3
    assert LATEST_VERSION == 3
    assert {"frames", "detections"} | VIDEO_TABLES | REVIEW_TABLES <= tables(path)


def test_pre_stage3_database_is_upgraded_and_keeps_its_data(tmp_path):
    path = tmp_path / "existing.db"
    with closing(sqlite3.connect(path)) as c:
        c.executescript(PRE_STAGE3)
    assert version(path) == 0

    SQLiteDatabase(str(path)).close()
    assert version(path) == 3
    assert tables(path) >= VIDEO_TABLES | REVIEW_TABLES
    with closing(sqlite3.connect(path)) as c:
        assert c.execute("SELECT raw_text FROM frames").fetchall() == [("A blue truck entering",)]
        assert c.execute("SELECT COUNT(*) FROM detections").fetchone() == (1,)

    # the existing event memory still works on the upgraded file and remembers the old visit
    mem = SQLiteObservationRepository(str(path))
    (s,) = mem.save(read_observation(Observation(
        timestamp=datetime(2026, 12, 6, 14, 0), drone_location="Gate B", altitude_m=20, battery_pct=80,
        camera_text="A blue truck entering the warehouse")))
    assert s.visit_no == 2 and s.previously_seen == datetime(2026, 12, 6, 9, 0)
    mem.close()


def test_migration_is_repeatable(tmp_path):
    path = str(tmp_path / "again.db")
    for _ in range(3):
        SQLiteDatabase(path).close()
        SQLiteObservationRepository(path).close()
    assert version(path) == 3


def test_newer_schema_is_refused_and_left_untouched(tmp_path):
    path = tmp_path / "future.db"
    with closing(sqlite3.connect(path)) as c:
        c.execute("PRAGMA user_version = 99")
    with pytest.raises(DatabaseSchemaError, match="schema version 99"):
        SQLiteDatabase(str(path))
    assert version(path) == 99 and tables(path) == set()


def test_failed_migration_rolls_back_completely(tmp_path):
    path = tmp_path / "broken.db"
    db = sqlite3.connect(path, isolation_level=None)

    def broken_step(conn):
        conn.execute("CREATE TABLE half_done (x INTEGER)")
        raise RuntimeError("disk full")

    with pytest.raises(RuntimeError, match="disk full"):
        initialise(db, (*MIGRATIONS, (LATEST_VERSION + 1, broken_step)))
    assert schema_version(db) == 0                           # all-or-nothing: not even v1-v3
    assert "half_done" not in tables(path) and "missions" not in tables(path)
    initialise(db)                                           # the real migrations still apply cleanly
    assert schema_version(db) == 3
    db.close()


def test_concurrent_first_opens_migrate_once(tmp_path):
    path = str(tmp_path / "race.db")
    errors: list[BaseException] = []

    def open_it():
        try:
            SQLiteDatabase(path).close()
        except BaseException as exc:                         # pragma: no cover - reported below
            errors.append(exc)

    threads = [threading.Thread(target=open_it) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == [] and version(path) == 3


def test_foreign_keys_are_enforced_on_the_video_connection(tmp_path):
    db = SQLiteDatabase(str(tmp_path / "fk.db"))
    assert db.scalar("PRAGMA foreign_keys") == 1
    db.close()


def test_version_2_database_with_missions_upgrades_to_3_and_keeps_them(tmp_path):
    """A mission store written before incident review (v2) gains the review tables, loses nothing."""
    from aegis.bootstrap.container import build_video_intelligence

    path = str(tmp_path / "v2.db")
    with closing(sqlite3.connect(path, isolation_level=None)) as c:
        initialise(c, MIGRATIONS[:2])
        assert schema_version(c) == 2
    store = build_video_intelligence(database_path=path)       # opens and migrates
    store.load_demo_mission()
    store.close()
    with closing(sqlite3.connect(path, isolation_level=None)) as c:
        c.execute("PRAGMA user_version = 2")                   # simulate: missions written under v2
        for t in sorted(REVIEW_TABLES):
            c.execute(f"DROP TABLE {t}")
    store = build_video_intelligence(database_path=path)
    assert version(path) == 3 and tables(path) >= REVIEW_TABLES
    assert store.queries.get_mission("AEGIS-DEMO-001").mission.frame_count == 24
    store.close()


def test_review_audit_trail_is_append_only(tmp_path):
    path = str(tmp_path / "audit.db")
    SQLiteDatabase(path).close()
    with closing(sqlite3.connect(path, isolation_level=None)) as c:
        c.execute("INSERT INTO incident_audit(incident_reference, action, actor, detail, created_at)"
                  " VALUES ('k@t', 'NOTE_ADDED', 'a', 'd', 'now')")
        with pytest.raises(sqlite3.DatabaseError, match="append-only"):
            c.execute("UPDATE incident_audit SET detail = 'changed'")
        with pytest.raises(sqlite3.DatabaseError, match="append-only"):
            c.execute("DELETE FROM incident_audit")
