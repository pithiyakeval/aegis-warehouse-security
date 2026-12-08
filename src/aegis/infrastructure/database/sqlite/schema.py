"""SQLite schema and versioned, in-place migrations.

The schema version is stored in ``PRAGMA user_version``:

  0  unversioned: an empty file, or a database written before Milestone 2
     Stage 3 (``frames`` / ``detections``, with or without ``presence_start``)
  1  event memory: ``frames``, ``detections`` (incl. ``presence_start``), indexes
  2  video intelligence: ``missions``, ``video_frames``, ``telemetry``,
     ``frame_telemetry`` (correlation results)
  3  incident review: ``incident_reviews``, ``incident_notes``, ``incident_audit``
     (human status, notes and the append-only audit trail)

Rules:
- Each version is applied in ONE transaction together with the version bump, so
  a failed migration leaves the database exactly as it was.
- ``BEGIN IMMEDIATE`` takes the write lock before the version is read, so two
  processes opening the same file cannot both apply a migration.
- Migrations only add tables, columns and indexes. Existing rows are kept.
- A database with a newer version than this code knows is refused, not modified.

Timestamps: event times (frames, telemetry, missions) are naive SITE-LOCAL time,
stored as fixed-width ISO-8601 text (microseconds) so text order is time order.
``created_at`` / ``updated_at`` / ``correlated_at`` are system record times in UTC.
"""
from __future__ import annotations

import logging
import sqlite3
from collections.abc import Callable

from aegis.core.exceptions import DatabaseSchemaError

log = logging.getLogger(__name__)

# ---------------------------------------------------------------- version 1
V1_EVENT_MEMORY = (
    """CREATE TABLE IF NOT EXISTS frames (
        id          INTEGER PRIMARY KEY AUTOINCREMENT,
        ts          TEXT NOT NULL,
        day         TEXT NOT NULL,
        location    TEXT NOT NULL,
        altitude_m  REAL,
        battery_pct INTEGER,
        raw_text    TEXT NOT NULL,
        reader      TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS detections (
        id           INTEGER PRIMARY KEY AUTOINCREMENT,
        frame_id     INTEGER NOT NULL REFERENCES frames(id),
        ts           TEXT NOT NULL,
        day          TEXT NOT NULL,
        location     TEXT NOT NULL,
        object_type  TEXT NOT NULL,
        label        TEXT NOT NULL,
        colour       TEXT,
        activity     TEXT,
        unidentified INTEGER NOT NULL DEFAULT 0,
        entity_key   TEXT NOT NULL,
        visit_no     INTEGER NOT NULL,
        visit_start  TEXT NOT NULL,
        presence_start TEXT
    )""",
)
V1_INDEXES = (
    "CREATE INDEX IF NOT EXISTS idx_frames_ts      ON frames(ts)",
    "CREATE INDEX IF NOT EXISTS idx_det_ts         ON detections(ts)",
    "CREATE INDEX IF NOT EXISTS idx_det_object     ON detections(object_type, label)",
    "CREATE INDEX IF NOT EXISTS idx_det_location   ON detections(location)",
    "CREATE INDEX IF NOT EXISTS idx_det_entity_day ON detections(entity_key, day)",
    "CREATE INDEX IF NOT EXISTS idx_det_entity_loc ON detections(entity_key, location, ts)",
)


def _columns(db: sqlite3.Connection, table: str) -> set[str]:
    return {row[1] for row in db.execute(f"PRAGMA table_info({table})")}


def _v1_event_memory(db: sqlite3.Connection) -> None:
    """Adopt an unversioned database: create what is missing, upgrade old columns."""
    for statement in V1_EVENT_MEMORY:
        db.execute(statement)
    if "presence_start" not in _columns(db, "detections"):     # Milestone 1 dwell tracking
        db.execute("ALTER TABLE detections ADD COLUMN presence_start TEXT")
        log.info("migrated database", extra={"step": "add detections.presence_start"})
    for statement in V1_INDEXES:
        db.execute(statement)


# ---------------------------------------------------------------- version 2
V2_VIDEO_INTELLIGENCE = (
    """CREATE TABLE missions (
        mission_id     TEXT PRIMARY KEY,
        mission_name   TEXT NOT NULL,
        source_id      TEXT NOT NULL,
        drone_id       TEXT NOT NULL,
        property_id    TEXT NOT NULL,
        status         TEXT NOT NULL
                       CHECK (status IN ('CREATED', 'PROCESSING', 'COMPLETED', 'FAILED')),
        started_at     TEXT,
        ended_at       TEXT,
        failure_reason TEXT,
        simulated      INTEGER NOT NULL DEFAULT 0 CHECK (simulated IN (0, 1)),
        metadata       TEXT NOT NULL DEFAULT '{}',
        created_at     TEXT NOT NULL,
        updated_at     TEXT NOT NULL
    )""",
    "CREATE INDEX idx_missions_started  ON missions(started_at)",
    "CREATE INDEX idx_missions_property ON missions(property_id, started_at)",
    "CREATE INDEX idx_missions_drone    ON missions(drone_id, started_at)",
    """CREATE TABLE video_frames (
        frame_id            TEXT PRIMARY KEY,
        mission_id          TEXT NOT NULL REFERENCES missions(mission_id) ON DELETE CASCADE,
        frame_number        INTEGER NOT NULL CHECK (frame_number >= 1),
        timestamp           TEXT NOT NULL,
        description         TEXT NOT NULL,
        source_id           TEXT NOT NULL,
        location_id         TEXT,
        image_reference     TEXT,          -- path/URI only; image bytes are never stored here
        telemetry_reference TEXT,
        processing_status   TEXT NOT NULL CHECK (processing_status IN ('PENDING', 'PROCESSED', 'FAILED')),
        metadata            TEXT NOT NULL DEFAULT '{}',
        created_at          TEXT NOT NULL,
        UNIQUE (mission_id, frame_number),
        CHECK (frame_id = mission_id || '-F' || printf('%06d', frame_number))
    )""",
    "CREATE INDEX idx_vframes_mission_ts ON video_frames(mission_id, timestamp)",
    "CREATE INDEX idx_vframes_ts         ON video_frames(timestamp)",
    "CREATE INDEX idx_vframes_location   ON video_frames(location_id, timestamp)",
    """CREATE TABLE telemetry (
        telemetry_id TEXT PRIMARY KEY,
        mission_id   TEXT NOT NULL REFERENCES missions(mission_id) ON DELETE CASCADE,
        sequence     INTEGER NOT NULL CHECK (sequence >= 1),
        drone_id     TEXT NOT NULL,
        timestamp    TEXT NOT NULL,
        latitude     REAL,
        longitude    REAL,
        altitude_m   REAL,
        heading_deg  REAL,
        speed_mps    REAL,
        battery_pct  REAL,
        location_id  TEXT,
        metadata     TEXT NOT NULL DEFAULT '{}',
        created_at   TEXT NOT NULL,
        UNIQUE (mission_id, sequence),
        CHECK (telemetry_id = mission_id || '-T' || printf('%06d', sequence))
    )""",
    "CREATE INDEX idx_telemetry_mission_ts ON telemetry(mission_id, timestamp)",
    "CREATE INDEX idx_telemetry_drone_ts   ON telemetry(drone_id, timestamp)",
    "CREATE INDEX idx_telemetry_ts         ON telemetry(timestamp)",
    # One correlation result per frame. A MISSING match can never carry a
    # telemetry reference or a time difference; EXACT always has a zero difference.
    """CREATE TABLE frame_telemetry (
        frame_id                TEXT PRIMARY KEY REFERENCES video_frames(frame_id) ON DELETE CASCADE,
        mission_id              TEXT NOT NULL REFERENCES missions(mission_id) ON DELETE CASCADE,
        telemetry_id            TEXT REFERENCES telemetry(telemetry_id) ON DELETE CASCADE,
        match_quality           TEXT NOT NULL CHECK (match_quality IN ('EXACT', 'APPROXIMATE', 'MISSING')),
        time_difference_seconds REAL,
        location_conflict       INTEGER NOT NULL CHECK (location_conflict IN (0, 1)),
        note                    TEXT NOT NULL,
        tolerance_seconds       REAL NOT NULL CHECK (tolerance_seconds >= 0),
        correlated_at           TEXT NOT NULL,
        CHECK ((match_quality = 'MISSING') = (telemetry_id IS NULL)),
        CHECK ((match_quality = 'MISSING') = (time_difference_seconds IS NULL)),
        CHECK (match_quality != 'EXACT' OR time_difference_seconds = 0),
        CHECK (match_quality != 'MISSING' OR location_conflict = 0)
    )""",
    "CREATE INDEX idx_frame_telemetry_mission ON frame_telemetry(mission_id, match_quality)",
    "CREATE INDEX idx_frame_telemetry_tel     ON frame_telemetry(telemetry_id)",
)


def _v2_video_intelligence(db: sqlite3.Connection) -> None:
    for statement in V2_VIDEO_INTELLIGENCE:
        db.execute(statement)


# ---------------------------------------------------------------- version 3
_REVIEW_STATUSES = "('NEW', 'ACKNOWLEDGED', 'INVESTIGATING', 'RESOLVED', 'FALSE_ALARM')"
V3_INCIDENT_REVIEW = (
    f"""CREATE TABLE incident_reviews (
        incident_reference TEXT PRIMARY KEY,
        status             TEXT NOT NULL CHECK (status IN {_REVIEW_STATUSES}),
        assignee           TEXT,
        version            INTEGER NOT NULL CHECK (version >= 1),
        created_at         TEXT NOT NULL,
        updated_at         TEXT NOT NULL
    )""",
    "CREATE INDEX idx_incident_reviews_status ON incident_reviews(status)",
    """CREATE TABLE incident_notes (
        id                 INTEGER PRIMARY KEY AUTOINCREMENT,
        incident_reference TEXT NOT NULL,
        author             TEXT NOT NULL CHECK (length(author) > 0),
        text               TEXT NOT NULL CHECK (length(text) > 0),
        created_at         TEXT NOT NULL
    )""",
    "CREATE INDEX idx_incident_notes_ref ON incident_notes(incident_reference, id)",
    f"""CREATE TABLE incident_audit (
        id                 INTEGER PRIMARY KEY AUTOINCREMENT,
        incident_reference TEXT NOT NULL,
        action             TEXT NOT NULL CHECK (action IN ('STATUS_CHANGED', 'ASSIGNED', 'NOTE_ADDED')),
        actor              TEXT NOT NULL CHECK (length(actor) > 0),
        detail             TEXT NOT NULL,
        from_status        TEXT CHECK (from_status IS NULL OR from_status IN {_REVIEW_STATUSES}),
        to_status          TEXT CHECK (to_status IS NULL OR to_status IN {_REVIEW_STATUSES}),
        created_at         TEXT NOT NULL
    )""",
    "CREATE INDEX idx_incident_audit_ref ON incident_audit(incident_reference, id)",
    # The audit trail is append-only: the database itself refuses edits and deletes.
    """CREATE TRIGGER incident_audit_no_update BEFORE UPDATE ON incident_audit
       BEGIN SELECT RAISE(ABORT, 'incident_audit is append-only'); END""",
    """CREATE TRIGGER incident_audit_no_delete BEFORE DELETE ON incident_audit
       BEGIN SELECT RAISE(ABORT, 'incident_audit is append-only'); END""",
)


def _v3_incident_review(db: sqlite3.Connection) -> None:
    for statement in V3_INCIDENT_REVIEW:
        db.execute(statement)


Migration = Callable[[sqlite3.Connection], None]

# (version, step). Append only; never edit or reorder a released step.
MIGRATIONS: tuple[tuple[int, Migration], ...] = (
    (1, _v1_event_memory),
    (2, _v2_video_intelligence),
    (3, _v3_incident_review),
)
LATEST_VERSION = MIGRATIONS[-1][0]


def schema_version(db: sqlite3.Connection) -> int:
    return int(db.execute("PRAGMA user_version").fetchone()[0])


def initialise(db: sqlite3.Connection, migrations: tuple[tuple[int, Migration], ...] = MIGRATIONS) -> None:
    """Bring the database to the latest schema version. Safe to call on every open."""
    latest = migrations[-1][0]
    found = schema_version(db)
    if found > latest:
        raise DatabaseSchemaError(
            f"The database is at schema version {found}, but this AEGIS version only knows up to "
            f"{latest}. Upgrade AEGIS; the database was not modified.")
    if found == latest:
        return
    if db.in_transaction:
        db.commit()
    db.execute("BEGIN IMMEDIATE")
    try:
        current = schema_version(db)            # re-read under the write lock
        if current > latest:
            raise DatabaseSchemaError(f"The database moved to schema version {current} while opening.")
        for version, step in migrations:
            if version > current:
                step(db)
                db.execute(f"PRAGMA user_version = {int(version)}")
                log.info("migrated database", extra={"schema_version": version})
    except BaseException:
        db.execute("ROLLBACK")
        raise
    db.execute("COMMIT")
