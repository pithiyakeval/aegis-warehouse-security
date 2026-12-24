"""SQLite schema and versioned, in-place migrations.

The schema version is stored in ``PRAGMA user_version``:

  0  unversioned: an empty file, or a database written before Milestone 2
     Stage 3 (``frames`` / ``detections``, with or without ``presence_start``)
  1  event memory: ``frames``, ``detections`` (incl. ``presence_start``), indexes
  2  video intelligence: ``missions``, ``video_frames``, ``telemetry``,
     ``frame_telemetry`` (correlation results)
  3  incident review: ``incident_reviews``, ``incident_notes``, ``incident_audit``
     (human status, notes and the append-only audit trail)
  4  mission security analysis: ``mission_analyses``, ``analysed_frames``,
     ``frame_detections``, ``rule_hits``, ``mission_incidents``, ``incident_evidence``,
     plus unique (id, mission) indexes on ``video_frames`` and ``telemetry``
  5  evidence provenance: ``incident_notifications`` (what was notified, written from
     which hit), ``rule_hit_basis`` (the detection, telemetry or history each hit was
     decided on), ``mission_analyses.perception_modality`` (what perception looked at)
  6  stored investigations: ``analyst_investigations`` (each answer the AI analyst API
     returned, with its conversation; model interpretation, never copied into evidence)

Before an existing, non-empty database FILE is upgraded, a verified copy is written
next to it (see ``backup.py``); if that copy cannot be made and verified, the upgrade
is refused and the file is left exactly as it was.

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
from aegis.infrastructure.database.sqlite.backup import backup_before_upgrade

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


# ---------------------------------------------------------------- version 4
# Mission security analysis: the persisted evidence chain
#   video_frames -> analysed_frames (+ frame_detections) -> rule_hits
#                -> incident_evidence -> mission_incidents
# IDs are derived from data and CHECK-constrained like v2. Composite foreign keys
# keep every record inside one mission. Every foreign key cascades from the mission,
# so removing a SIMULATED mission (the only kind that can be removed) still works.
_LEVELS = "('LOW', 'MEDIUM', 'HIGH', 'CRITICAL')"
V4_UNIQUE_KEYS = (
    # Parent keys for the composite foreign keys below. frame_id / telemetry_id are
    # already primary keys, so these can only fail on a damaged file; checked first.
    ("video_frames", ("frame_id", "mission_id"), "idx_vframes_frame_mission"),
    ("telemetry", ("telemetry_id", "mission_id"), "idx_telemetry_id_mission"),
)
V4_MISSION_ANALYSIS = (
    """CREATE TABLE mission_analyses (
        mission_id           TEXT PRIMARY KEY REFERENCES missions(mission_id) ON DELETE CASCADE,
        analysis_version     INTEGER NOT NULL CHECK (analysis_version >= 1),
        config_fingerprint   TEXT NOT NULL CHECK (length(config_fingerprint) = 64),
        evidence_fingerprint TEXT NOT NULL CHECK (length(evidence_fingerprint) = 64),
        reader               TEXT NOT NULL CHECK (length(reader) > 0),
        settings             TEXT NOT NULL,          -- JSON: what the config fingerprint covers
        frame_count          INTEGER NOT NULL CHECK (frame_count >= 0),
        detection_count      INTEGER NOT NULL CHECK (detection_count >= 0),
        hit_count            INTEGER NOT NULL CHECK (hit_count >= 0),
        incident_count       INTEGER NOT NULL CHECK (incident_count >= 0),
        analysed_at          TEXT NOT NULL           -- system time (UTC)
    )""",
    # One row per frame of the mission, including frames that could not be evaluated.
    # location_id NULL = the frame reported no location (never substituted).
    """CREATE TABLE analysed_frames (
        frame_id                 TEXT PRIMARY KEY,
        mission_id               TEXT NOT NULL REFERENCES mission_analyses(mission_id) ON DELETE CASCADE,
        timestamp                TEXT NOT NULL,
        location_id              TEXT,
        telemetry_quality        TEXT NOT NULL
                                 CHECK (telemetry_quality IN ('EXACT', 'APPROXIMATE', 'MISSING')),
        telemetry_id             TEXT,
        telemetry_offset_seconds REAL,
        battery_pct              REAL CHECK (battery_pct IS NULL OR battery_pct BETWEEN 0 AND 100),
        altitude_m               REAL CHECK (altitude_m IS NULL OR altitude_m >= 0),
        unavailable_rules        TEXT NOT NULL,      -- JSON array of rule IDs that could not be evaluated
        UNIQUE (frame_id, mission_id),
        FOREIGN KEY (frame_id, mission_id) REFERENCES video_frames(frame_id, mission_id) ON DELETE CASCADE,
        FOREIGN KEY (telemetry_id, mission_id) REFERENCES telemetry(telemetry_id, mission_id)
            ON DELETE CASCADE,
        CHECK ((telemetry_quality = 'MISSING') = (telemetry_id IS NULL)),
        CHECK ((telemetry_quality = 'MISSING') = (telemetry_offset_seconds IS NULL)),
        CHECK (telemetry_quality != 'EXACT' OR telemetry_offset_seconds = 0),
        CHECK (telemetry_id IS NOT NULL OR (battery_pct IS NULL AND altitude_m IS NULL))
    )""",
    "CREATE INDEX idx_analysed_frames_mission_ts ON analysed_frames(mission_id, timestamp)",
    """CREATE TABLE frame_detections (
        frame_id     TEXT NOT NULL REFERENCES analysed_frames(frame_id) ON DELETE CASCADE,
        ordinal      INTEGER NOT NULL CHECK (ordinal >= 1),
        object_type  TEXT NOT NULL CHECK (object_type IN ('person', 'vehicle', 'animal', 'smoke', 'fire')),
        label        TEXT NOT NULL CHECK (length(label) > 0),
        colour       TEXT,
        activity     TEXT,
        unidentified INTEGER NOT NULL CHECK (unidentified IN (0, 1)),
        PRIMARY KEY (frame_id, ordinal)
    )""",
    f"""CREATE TABLE mission_incidents (
        incident_id    TEXT PRIMARY KEY,
        mission_id     TEXT NOT NULL REFERENCES mission_analyses(mission_id) ON DELETE CASCADE,
        ordinal        INTEGER NOT NULL CHECK (ordinal >= 1),
        incident_key   TEXT NOT NULL CHECK (length(incident_key) > 0),
        location       TEXT NOT NULL,
        level          TEXT NOT NULL CHECK (level IN {_LEVELS}),
        title          TEXT NOT NULL,
        reason         TEXT NOT NULL,
        recommendation TEXT NOT NULL,
        opened_at      TEXT NOT NULL,
        last_seen      TEXT NOT NULL,
        auto_status    TEXT NOT NULL CHECK (auto_status IN ('OPEN', 'CLOSED')),
        closed_at      TEXT,
        rule_ids       TEXT NOT NULL,                -- JSON array, ascending
        UNIQUE (mission_id, ordinal),
        UNIQUE (incident_id, mission_id),
        CHECK (incident_id = mission_id || '-I' || printf('%03d', ordinal)),
        CHECK ((auto_status = 'CLOSED') = (closed_at IS NOT NULL)),
        CHECK (last_seen >= opened_at)
    )""",
    "CREATE INDEX idx_mission_incidents_opened ON mission_incidents(mission_id, opened_at)",
    f"""CREATE TABLE rule_hits (
        hit_id         TEXT PRIMARY KEY,
        frame_id       TEXT NOT NULL,
        mission_id     TEXT NOT NULL,
        ordinal        INTEGER NOT NULL CHECK (ordinal >= 1),
        rule_id        INTEGER NOT NULL CHECK (rule_id >= 1),
        rule_name      TEXT NOT NULL,
        level          TEXT NOT NULL CHECK (level IN {_LEVELS}),
        title          TEXT NOT NULL,
        reason         TEXT NOT NULL,
        recommendation TEXT NOT NULL,
        incident_key   TEXT NOT NULL CHECK (length(incident_key) > 0),
        location       TEXT NOT NULL,
        timestamp      TEXT NOT NULL,
        UNIQUE (frame_id, ordinal),
        UNIQUE (hit_id, mission_id),
        FOREIGN KEY (frame_id, mission_id) REFERENCES analysed_frames(frame_id, mission_id)
            ON DELETE CASCADE,
        CHECK (hit_id = frame_id || '-H' || printf('%02d', ordinal))
    )""",
    "CREATE INDEX idx_rule_hits_mission_ts ON rule_hits(mission_id, timestamp)",
    # Which hits are the evidence of which incident. Each hit is evidence of exactly
    # one incident, and both always belong to the same mission.
    """CREATE TABLE incident_evidence (
        incident_id TEXT NOT NULL,
        hit_id      TEXT NOT NULL UNIQUE,
        mission_id  TEXT NOT NULL,
        ordinal     INTEGER NOT NULL CHECK (ordinal >= 1),
        PRIMARY KEY (incident_id, hit_id),
        UNIQUE (incident_id, ordinal),
        FOREIGN KEY (incident_id, mission_id) REFERENCES mission_incidents(incident_id, mission_id)
            ON DELETE CASCADE,
        FOREIGN KEY (hit_id, mission_id) REFERENCES rule_hits(hit_id, mission_id) ON DELETE CASCADE
    )""",
)


def _v4_mission_analysis(db: sqlite3.Connection) -> None:
    for table, columns, index in V4_UNIQUE_KEYS:
        cols = ", ".join(columns)
        duplicate = db.execute(
            f"SELECT {cols} FROM {table} GROUP BY {cols} HAVING COUNT(*) > 1 LIMIT 1").fetchone()
        if duplicate is not None:
            # Raised inside the migration transaction: nothing is changed, the version stays as it was.
            raise DatabaseSchemaError(
                f"Cannot upgrade to schema version 4: table {table} has duplicate ({cols}) rows. "
                "The database was not modified; repair or restore it first.")
        db.execute(f"CREATE UNIQUE INDEX {index} ON {table}({cols})")
    for statement in V4_MISSION_ANALYSIS:
        db.execute(statement)


# ---------------------------------------------------------------- version 5
V5_EVIDENCE_PROVENANCE = (
    # What the perception step looked at. Every analysis so far read TEXT descriptions
    # (simulated perception); the reader column already names the method ("keyword").
    # Allowed values are checked by the application: SQLite cannot widen a CHECK later.
    """ALTER TABLE mission_analyses
        ADD COLUMN perception_modality TEXT NOT NULL DEFAULT 'TEXT_DESCRIPTION'""",
    # Parent key for rule_hit_basis' telemetry reference (frame_id is already the key).
    "CREATE UNIQUE INDEX idx_analysed_frames_frame_telemetry ON analysed_frames(frame_id, telemetry_id)",
    # Each notification the incident manager produced, in order, and the hit it was
    # written from. That hit must be evidence of the same incident.
    f"""CREATE TABLE incident_notifications (
        notification_id TEXT PRIMARY KEY,
        incident_id     TEXT NOT NULL,
        mission_id      TEXT NOT NULL,
        ordinal         INTEGER NOT NULL CHECK (ordinal >= 1),
        kind            TEXT NOT NULL CHECK (kind IN ('NEW', 'ESCALATED', 'UPDATED')),
        level           TEXT NOT NULL CHECK (level IN {_LEVELS}),
        title           TEXT NOT NULL,
        reason          TEXT NOT NULL,
        recommendation  TEXT NOT NULL,
        timestamp       TEXT NOT NULL,              -- site-local time of the triggering frame
        hit_id          TEXT NOT NULL,
        frame_id        TEXT NOT NULL,
        UNIQUE (incident_id, ordinal),
        FOREIGN KEY (incident_id, mission_id) REFERENCES mission_incidents(incident_id, mission_id)
            ON DELETE CASCADE,
        FOREIGN KEY (incident_id, hit_id) REFERENCES incident_evidence(incident_id, hit_id)
            ON DELETE CASCADE,
        CHECK (notification_id = incident_id || '-N' || printf('%02d', ordinal)),
        CHECK (substr(hit_id, 1, length(frame_id) + 2) = frame_id || '-H')
    )""",
    "CREATE INDEX idx_incident_notifications_mission_ts ON incident_notifications(mission_id, timestamp)",
    "CREATE INDEX idx_incident_notifications_hit ON incident_notifications(hit_id)",
    # What each hit was decided on. DETECTION / HISTORY items name a detection of the
    # hit's own frame; a TELEMETRY item names the telemetry matched to that frame.
    """CREATE TABLE rule_hit_basis (
        hit_id            TEXT NOT NULL REFERENCES rule_hits(hit_id) ON DELETE CASCADE,
        ordinal           INTEGER NOT NULL CHECK (ordinal >= 1),
        kind              TEXT NOT NULL CHECK (kind IN ('DETECTION', 'TELEMETRY', 'HISTORY')),
        frame_id          TEXT NOT NULL,
        detection_ordinal INTEGER CHECK (detection_ordinal IS NULL OR detection_ordinal >= 1),
        telemetry_id      TEXT,
        facts             TEXT NOT NULL,            -- JSON object: the values the rule compared
        PRIMARY KEY (hit_id, ordinal),
        FOREIGN KEY (frame_id, detection_ordinal) REFERENCES frame_detections(frame_id, ordinal)
            ON DELETE CASCADE,
        FOREIGN KEY (frame_id, telemetry_id) REFERENCES analysed_frames(frame_id, telemetry_id)
            ON DELETE CASCADE,
        CHECK ((kind = 'TELEMETRY') = (detection_ordinal IS NULL)),
        CHECK ((kind = 'TELEMETRY') = (telemetry_id IS NOT NULL)),
        CHECK (substr(hit_id, 1, length(frame_id) + 2) = frame_id || '-H')
    )""",
)
V5_TABLES = ("incident_notifications", "rule_hit_basis")


def _v5_evidence_provenance(db: sqlite3.Connection) -> None:
    for statement in V5_EVIDENCE_PROVENANCE:
        db.execute(statement)


# ---------------------------------------------------------------- version 6
V6_ANALYST_INVESTIGATIONS = (
    # One row per answered investigation: what the analyst API returned (COMPLETE or
    # NO_VALID_ANSWER), written in the same request. A resumed investigation replaces its row.
    # The response is model interpretation over stored evidence; it is never copied into the
    # incident, review or evidence tables. ``asked_by`` is a role, never a key or fingerprint.
    """CREATE TABLE analyst_investigations (
        investigation_id  TEXT PRIMARY KEY CHECK (length(investigation_id) = 32),
        mission_id        TEXT NOT NULL REFERENCES missions(mission_id) ON DELETE CASCADE,
        conversation_id   TEXT NOT NULL CHECK (length(conversation_id) BETWEEN 1 AND 64),
        question          TEXT NOT NULL CHECK (length(question) > 0),
        status            TEXT NOT NULL CHECK (status IN ('COMPLETE', 'NO_VALID_ANSWER', 'INTERRUPTED')),
        confidence_label  TEXT NOT NULL,
        model             TEXT NOT NULL,
        duration_ms       INTEGER NOT NULL CHECK (duration_ms >= 0),
        asked_by          TEXT NOT NULL CHECK (asked_by IN ('operator', 'local')),
        resumed           INTEGER NOT NULL DEFAULT 0 CHECK (resumed IN (0, 1)),
        answered_at       TEXT NOT NULL,            -- UTC: when the API returned this answer
        response_json     TEXT NOT NULL,            -- the validated AgentResponse, as returned
        conversation_json TEXT NOT NULL             -- the conversation returned with it
    )""",
    "CREATE INDEX idx_analyst_investigations_answered ON analyst_investigations(answered_at)",
    "CREATE INDEX idx_analyst_investigations_mission ON analyst_investigations(mission_id, answered_at)",
    "CREATE INDEX idx_analyst_investigations_conversation "
    "ON analyst_investigations(conversation_id, answered_at)",
)


def _v6_analyst_investigations(db: sqlite3.Connection) -> None:
    for statement in V6_ANALYST_INVESTIGATIONS:
        db.execute(statement)


Migration = Callable[[sqlite3.Connection], None]

# (version, step). Append only; never edit or reorder a released step.
MIGRATIONS: tuple[tuple[int, Migration], ...] = (
    (1, _v1_event_memory),
    (2, _v2_video_intelligence),
    (3, _v3_incident_review),
    (4, _v4_mission_analysis),
    (5, _v5_evidence_provenance),
    (6, _v6_analyst_investigations),
)
LATEST_VERSION = MIGRATIONS[-1][0]


def schema_version(db: sqlite3.Connection) -> int:
    return int(db.execute("PRAGMA user_version").fetchone()[0])


Backup = Callable[[sqlite3.Connection, int], object]


def initialise(db: sqlite3.Connection, migrations: tuple[tuple[int, Migration], ...] = MIGRATIONS,
               backup: Backup = backup_before_upgrade) -> None:
    """Bring the database to the latest schema version. Safe to call on every open.

    An existing, non-empty database file is copied and the copy verified first
    (`backup`), under the same write lock as the upgrade; if that fails, nothing
    is upgraded.
    """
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
        if current < latest:
            backup(db, latest)
        for version, step in migrations:
            if version > current:
                step(db)
                db.execute(f"PRAGMA user_version = {int(version)}")
                log.info("migrated database", extra={"schema_version": version})
    except BaseException:
        db.execute("ROLLBACK")
        raise
    db.execute("COMMIT")
