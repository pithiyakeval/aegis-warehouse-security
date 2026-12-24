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
from aegis.infrastructure.database.sqlite.schema import (
    LATEST_VERSION,
    MIGRATIONS,
    V5_TABLES,
    initialise,
    schema_version,
)
from aegis.infrastructure.perception.keyword_reader import read_observation

VIDEO_TABLES = {"missions", "video_frames", "telemetry", "frame_telemetry"}
REVIEW_TABLES = {"incident_reviews", "incident_notes", "incident_audit"}
# Tables added by v4 and later (mission security analysis and its provenance).
ANALYSIS_TABLES = {
    "mission_analyses",
    "analysed_frames",
    "frame_detections",
    "rule_hits",
    "mission_incidents",
    "incident_evidence",
    "analyst_investigations",
    *V5_TABLES,
}
V4_INDEXES = ("idx_vframes_frame_mission", "idx_telemetry_id_mission")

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


def drop_v4_objects(c: sqlite3.Connection) -> None:
    """Remove what schema v4 and later added, leaving a file exactly as v3 wrote it."""
    for t in (
        "analyst_investigations",
        *V5_TABLES,
        "incident_evidence",
        "rule_hits",
        "mission_incidents",
        "frame_detections",
        "analysed_frames",
        "mission_analyses",
    ):
        c.execute(f"DROP TABLE {t}")
    for index in V4_INDEXES:
        c.execute(f"DROP INDEX {index}")


def tables(path) -> set[str]:
    with closing(sqlite3.connect(path)) as c:
        return {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def version(path) -> int:
    with closing(sqlite3.connect(path)) as c:
        return schema_version(c)


def test_new_database_is_created_at_the_latest_version(tmp_path):
    path = tmp_path / "new.db"
    SQLiteDatabase(str(path)).close()
    assert version(path) == LATEST_VERSION
    assert LATEST_VERSION == 6
    assert tables(path) >= ANALYSIS_TABLES
    assert {"frames", "detections"} | VIDEO_TABLES | REVIEW_TABLES <= tables(path)


def test_pre_stage3_database_is_upgraded_and_keeps_its_data(tmp_path):
    path = tmp_path / "existing.db"
    with closing(sqlite3.connect(path)) as c:
        c.executescript(PRE_STAGE3)
    assert version(path) == 0

    SQLiteDatabase(str(path)).close()
    assert version(path) == LATEST_VERSION
    assert tables(path) >= VIDEO_TABLES | REVIEW_TABLES | ANALYSIS_TABLES
    with closing(sqlite3.connect(path)) as c:
        assert c.execute("SELECT raw_text FROM frames").fetchall() == [("A blue truck entering",)]
        assert c.execute("SELECT COUNT(*) FROM detections").fetchone() == (1,)

    # the existing event memory still works on the upgraded file and remembers the old visit
    mem = SQLiteObservationRepository(str(path))
    (s,) = mem.save(
        read_observation(
            Observation(
                timestamp=datetime(2026, 12, 6, 14, 0),
                drone_location="Gate B",
                altitude_m=20,
                battery_pct=80,
                camera_text="A blue truck entering the warehouse",
            )
        )
    )
    assert s.visit_no == 2 and s.previously_seen == datetime(2026, 12, 6, 9, 0)
    mem.close()


def test_migration_is_repeatable(tmp_path):
    path = str(tmp_path / "again.db")
    for _ in range(3):
        SQLiteDatabase(path).close()
        SQLiteObservationRepository(path).close()
    assert version(path) == LATEST_VERSION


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
    assert schema_version(db) == 0  # all-or-nothing: not even v1-v4
    assert "half_done" not in tables(path) and "missions" not in tables(path)
    initialise(db)  # the real migrations still apply cleanly
    assert schema_version(db) == LATEST_VERSION
    db.close()


def test_concurrent_first_opens_migrate_once(tmp_path):
    path = str(tmp_path / "race.db")
    errors: list[BaseException] = []

    def open_it():
        try:
            SQLiteDatabase(path).close()
        except BaseException as exc:  # pragma: no cover - reported below
            errors.append(exc)

    threads = [threading.Thread(target=open_it) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == [] and version(path) == LATEST_VERSION


def test_foreign_keys_are_enforced_on_the_video_connection(tmp_path):
    db = SQLiteDatabase(str(tmp_path / "fk.db"))
    assert db.scalar("PRAGMA foreign_keys") == 1
    db.close()


def test_version_2_database_with_missions_upgrades_and_keeps_them(tmp_path):
    """A mission store written before incident review (v2) gains the review tables, loses nothing."""
    from aegis.bootstrap.container import build_video_intelligence

    path = str(tmp_path / "v2.db")
    with closing(sqlite3.connect(path, isolation_level=None)) as c:
        initialise(c, MIGRATIONS[:2])
        assert schema_version(c) == 2
    store = build_video_intelligence(database_path=path)  # opens and migrates
    store.load_demo_mission()
    store.close()
    with closing(sqlite3.connect(path, isolation_level=None)) as c:
        c.execute("PRAGMA user_version = 2")  # simulate: missions written under v2
        drop_v4_objects(c)
        for t in sorted(REVIEW_TABLES):
            c.execute(f"DROP TABLE {t}")
    store = build_video_intelligence(database_path=path)
    assert version(path) == LATEST_VERSION and tables(path) >= REVIEW_TABLES | ANALYSIS_TABLES
    assert store.queries.get_mission("AEGIS-DEMO-001").mission.frame_count == 24
    store.close()


def test_review_audit_trail_is_append_only(tmp_path):
    path = str(tmp_path / "audit.db")
    SQLiteDatabase(path).close()
    with closing(sqlite3.connect(path, isolation_level=None)) as c:
        c.execute(
            "INSERT INTO incident_audit(incident_reference, action, actor, detail, created_at)"
            " VALUES ('k@t', 'NOTE_ADDED', 'a', 'd', 'now')"
        )
        with pytest.raises(sqlite3.DatabaseError, match="append-only"):
            c.execute("UPDATE incident_audit SET detail = 'changed'")
        with pytest.raises(sqlite3.DatabaseError, match="append-only"):
            c.execute("DELETE FROM incident_audit")


# ---------------------------------------------------------------- v3 -> v4 (mission security analysis)
OLDER_TABLES = {"frames", "detections"} | VIDEO_TABLES | REVIEW_TABLES
REVIEWED = "person:Gate A@2026-12-07T00:30:00"


def populated_v3_file(path: str) -> None:
    """A realistic v3 file: legacy observations, the demo mission, a review with a note and audit trail."""
    from aegis.bootstrap.container import (
        build_incident_reviews,
        build_pipeline,
        build_video_intelligence,
        demo_observations,
    )
    from aegis.domain.incidents.review import ReviewStatus

    store = build_video_intelligence(database_path=path)
    store.load_demo_mission()
    store.close()
    pipeline = build_pipeline(database_path=path)
    pipeline.run(demo_observations())
    pipeline.close()
    reviews = build_incident_reviews(database_path=path)
    reviews.service.change_status(REVIEWED, ReviewStatus.ACKNOWLEDGED, "Asha")
    reviews.service.add_note(REVIEWED, "Checked the gate camera.", "Asha")
    reviews.close()
    with closing(sqlite3.connect(path, isolation_level=None)) as c:
        drop_v4_objects(c)
        c.execute("PRAGMA user_version = 3")


def contents(path) -> dict[str, list[tuple]]:
    """Every row of every pre-v4 table (including sqlite_sequence), in a stable order."""
    with closing(sqlite3.connect(path)) as c:
        names = [r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")]
        return {
            n: sorted(c.execute(f"SELECT * FROM {n}").fetchall(), key=repr)
            for n in names
            if n not in ANALYSIS_TABLES
        }


def definitions(path) -> set[tuple[str, str, str]]:
    """Every schema object (type, name, SQL) that existed before v4."""
    with closing(sqlite3.connect(path)) as c:
        rows = c.execute("SELECT type, name, tbl_name, sql FROM sqlite_master").fetchall()
        return {
            (t, n, s or "") for t, n, table, s in rows if table not in ANALYSIS_TABLES and n not in V4_INDEXES
        }


def names(path, kind: str) -> set[str]:
    with closing(sqlite3.connect(path)) as c:
        return {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type=?", (kind,))}


def test_populated_v3_database_upgrades_to_v4_and_keeps_every_row(tmp_path):
    path = str(tmp_path / "v3.db")
    populated_v3_file(path)
    assert version(path) == 3 and not ANALYSIS_TABLES & tables(path)
    before, schema_before = contents(path), definitions(path)
    assert all(before[t] for t in OLDER_TABLES), "every older table holds rows, so the check means something"

    SQLiteDatabase(path).close()

    assert version(path) == LATEST_VERSION
    assert tables(path) >= ANALYSIS_TABLES and set(V4_INDEXES) <= names(path, "index")
    assert contents(path) == before  # reviews, notes, audit, legacy rows: all kept
    assert definitions(path) == schema_before  # no older table, index or trigger changed
    with closing(sqlite3.connect(path)) as c:
        assert c.execute("PRAGMA foreign_key_check").fetchall() == []


def test_failed_v4_migration_leaves_the_database_at_v3_unchanged(tmp_path):
    path = str(tmp_path / "v3.db")
    populated_v3_file(path)
    before, schema_before = contents(path), definitions(path)
    real_v4 = MIGRATIONS[3][1]

    def v4_then_fail(conn):
        real_v4(conn)  # everything v4 does ...
        raise RuntimeError("disk full")  # ... then a failure before the version bump

    db = sqlite3.connect(path, isolation_level=None)
    with pytest.raises(RuntimeError, match="disk full"):
        initialise(db, (*MIGRATIONS[:3], (4, v4_then_fail)))
    db.close()
    assert version(path) == 3
    assert not ANALYSIS_TABLES & tables(path) and not set(V4_INDEXES) & names(path, "index")
    assert contents(path) == before and definitions(path) == schema_before
    SQLiteDatabase(path).close()  # the real migration still applies afterwards
    assert version(path) == LATEST_VERSION and contents(path) == before


@pytest.mark.parametrize(("table", "key"), [("video_frames", "frame_id"), ("telemetry", "telemetry_id")])
def test_duplicate_keys_refuse_the_v4_upgrade_without_changing_anything(tmp_path, table, key):
    """A damaged v3 file (duplicate ids) is refused, not repaired: no row is deleted or changed."""
    path = str(tmp_path / "damaged.db")
    with closing(sqlite3.connect(path, isolation_level=None)) as c:
        initialise(c, MIGRATIONS[:3])
        c.execute(f"DROP TABLE {table}")
        c.execute(f"CREATE TABLE {table} ({key} TEXT, mission_id TEXT)")  # no primary key any more
        c.executemany(f"INSERT INTO {table} VALUES (?, ?)", [("M-X000001", "M")] * 2)
    with pytest.raises(DatabaseSchemaError, match=f"{table} has duplicate"):
        SQLiteDatabase(path)
    assert version(path) == 3 and not ANALYSIS_TABLES & tables(path)
    assert not set(V4_INDEXES) & names(path, "index")
    with closing(sqlite3.connect(path)) as c:
        assert c.execute(f"SELECT COUNT(*) FROM {table}").fetchone() == (2,)
