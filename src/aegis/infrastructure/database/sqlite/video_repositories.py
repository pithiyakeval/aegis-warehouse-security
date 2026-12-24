"""SQLite repositories for missions, video frames, telemetry and correlation results.

Implement the ports in ``aegis.application.ports``. All SQL is parameterised. Rows
are converted back into domain models and RE-VALIDATED on every read, so a
corrupt or tampered row raises ``DataIntegrityError`` instead of reaching the
application as a plausible-looking record.
"""
from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator, Sequence
from datetime import datetime
from typing import Any, TypeVar

from pydantic import BaseModel, ValidationError

from aegis.core.exceptions import (
    ConcurrentUpdateError,
    DataIntegrityError,
    DuplicateRecordError,
    RecordNotFoundError,
)
from aegis.core.pagination import DEFAULT_PAGE_SIZE, Page, check_page
from aegis.domain.telemetry import (
    CorrelationQuality,
    FrameTelemetryLink,
    TelemetryCorrelation,
    TelemetryRecord,
)
from aegis.domain.video import MissionStatus, VideoFrame, VideoMission
from aegis.infrastructure.database.sqlite.database import SQLiteDatabase

M = TypeVar("M", bound=BaseModel)
_IN_CHUNK = 500       # stay well below SQLite's bound-parameter limit


# ------------------------------------------------------------------ helpers
def _site_time(dt: datetime | None) -> str | None:
    """Naive site-local time -> fixed-width ISO text (text order == time order)."""
    if dt is None:
        return None
    if dt.tzinfo is not None:      # the domain already forbids this; never convert silently
        raise ValueError("site-local timestamps must be naive")
    return dt.isoformat(timespec="microseconds")


def _metadata(value: dict[str, Any]) -> str:
    return json.dumps(value, sort_keys=True, allow_nan=False)


def _rebuild(model: type[M], data: dict[str, Any], kind: str, record_id: str) -> M:
    try:
        return model.model_validate(data)
    except ValidationError as exc:
        fields = ", ".join(".".join(str(p) for p in e["loc"]) or "record" for e in exc.errors())
        raise DataIntegrityError(f"Stored {kind} {record_id} failed validation ({fields}).") from None


def _parse_time(raw: str | None, kind: str, record_id: str) -> datetime | None:
    if raw is None:
        return None
    try:
        return datetime.fromisoformat(raw)
    except ValueError:
        raise DataIntegrityError(f"Stored {kind} {record_id} has an unreadable timestamp.") from None


def _parse_metadata(raw: str, kind: str, record_id: str) -> Any:
    try:
        return json.loads(raw)
    except ValueError:
        raise DataIntegrityError(f"Stored {kind} {record_id} has unreadable metadata.") from None


def _integrity(exc: sqlite3.IntegrityError, what: str) -> Exception:
    """Map a constraint failure to an explicit AEGIS error."""
    message = str(exc)
    if "UNIQUE" in message or "PRIMARY KEY" in message:
        return DuplicateRecordError(f"{what} is already stored; nothing was written.")
    if "FOREIGN KEY" in message:
        return RecordNotFoundError(f"{what} refers to a missing mission, frame or telemetry record.")
    return DataIntegrityError(f"{what} violates a database constraint ({message}).")


def _chunks(items: Sequence[str]) -> Iterator[Sequence[str]]:
    for i in range(0, len(items), _IN_CHUNK):
        yield items[i:i + _IN_CHUNK]


def _like_pattern(text: str) -> str:
    """Substring pattern with LIKE wildcards in the user's text made literal."""
    escaped = text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


# ------------------------------------------------------------------ missions
class SQLiteMissionRepository:
    def __init__(self, db: SQLiteDatabase) -> None:
        self._db = db

    _SELECT = ("SELECT m.*, (SELECT COUNT(*) FROM video_frames f WHERE f.mission_id = m.mission_id)"
               " AS frame_count FROM missions m")

    def add(self, mission: VideoMission) -> None:
        now = self._db.now_iso()
        try:
            with self._db.write() as tx:
                tx.execute(
                    "INSERT INTO missions(mission_id, mission_name, source_id, drone_id, property_id,"
                    " status, started_at, ended_at, failure_reason, simulated, metadata,"
                    " created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (mission.mission_id, mission.mission_name, mission.source_id, mission.drone_id,
                     mission.property_id, mission.status.value, _site_time(mission.started_at),
                     _site_time(mission.ended_at), mission.failure_reason, int(mission.simulated),
                     _metadata(mission.metadata), now, now))
        except sqlite3.IntegrityError as exc:
            raise _integrity(exc, f"Mission {mission.mission_id}") from None

    def get(self, mission_id: str) -> VideoMission | None:
        rows = self._db.query(f"{self._SELECT} WHERE m.mission_id = ?", (mission_id,))
        return self._to_mission(rows[0]) if rows else None

    def update(self, mission: VideoMission, expected_status: MissionStatus) -> None:
        with self._db.write() as tx:
            cur = tx.execute(
                "UPDATE missions SET status=?, started_at=?, ended_at=?, failure_reason=?, updated_at=?"
                " WHERE mission_id=? AND status=?",
                (mission.status.value, _site_time(mission.started_at), _site_time(mission.ended_at),
                 mission.failure_reason, self._db.now_iso(), mission.mission_id, expected_status.value))
            if cur.rowcount == 1:
                return
            exists = tx.execute("SELECT status FROM missions WHERE mission_id=?",
                                (mission.mission_id,)).fetchone()
        if exists is None:
            raise RecordNotFoundError(f"Mission {mission.mission_id} does not exist.")
        raise ConcurrentUpdateError(f"Mission {mission.mission_id} is now {exists['status']} (expected "
                                    f"{expected_status}); it was changed by someone else. Reload it.")

    def list_page(self, limit: int = DEFAULT_PAGE_SIZE, offset: int = 0, *,
                  allowed: frozenset[str] | None = None) -> Page[VideoMission]:
        check_page(limit, offset)
        if allowed == frozenset():
            return Page((), 0, limit, offset)
        ids = tuple(sorted(allowed or ()))
        clause = " WHERE m.mission_id IN (" + ",".join("?" for _ in ids) + ")" if ids else ""
        total = int(self._db.scalar("SELECT COUNT(*) FROM missions m" + clause, ids))
        rows = self._db.query(f"{self._SELECT}{clause} ORDER BY m.started_at IS NULL, m.started_at DESC,"
                              " m.created_at DESC, m.mission_id LIMIT ? OFFSET ?", (*ids, limit, offset))
        return Page(tuple(self._to_mission(r) for r in rows), total, limit, offset)

    def delete_simulated(self, mission_id: str) -> bool:
        with self._db.write() as tx:      # ON DELETE CASCADE removes frames, telemetry, correlations
            cur = tx.execute("DELETE FROM missions WHERE mission_id=? AND simulated=1", (mission_id,))
        return cur.rowcount == 1

    @staticmethod
    def _to_mission(row: sqlite3.Row) -> VideoMission:
        mid = row["mission_id"]
        return _rebuild(VideoMission, {
            "mission_id": mid, "mission_name": row["mission_name"], "source_id": row["source_id"],
            "drone_id": row["drone_id"], "property_id": row["property_id"], "status": row["status"],
            "started_at": _parse_time(row["started_at"], "mission", mid),
            "ended_at": _parse_time(row["ended_at"], "mission", mid),
            "frame_count": row["frame_count"], "failure_reason": row["failure_reason"],
            "simulated": bool(row["simulated"]),
            "metadata": _parse_metadata(row["metadata"], "mission", mid),
        }, "mission", mid)


# ------------------------------------------------------------------ frames
class SQLiteVideoFrameRepository:
    def __init__(self, db: SQLiteDatabase) -> None:
        self._db = db

    def add(self, frame: VideoFrame) -> None:
        try:
            with self._db.write() as tx:
                tx.execute(
                    "INSERT INTO video_frames(frame_id, mission_id, frame_number, timestamp, description,"
                    " source_id, location_id, image_reference, telemetry_reference, processing_status,"
                    " metadata, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                    (frame.frame_id, frame.mission_id, frame.frame_number, _site_time(frame.timestamp),
                     frame.description, frame.source_id, frame.location_id, frame.image_reference,
                     frame.telemetry_reference, frame.processing_status.value,
                     _metadata(frame.metadata), self._db.now_iso()))
        except sqlite3.IntegrityError as exc:
            raise _integrity(exc, f"Frame {frame.frame_id}") from None

    def get(self, frame_id: str) -> VideoFrame | None:
        rows = self._db.query("SELECT * FROM video_frames WHERE frame_id = ?", (frame_id,))
        return self._to_frame(rows[0]) if rows else None

    def last_frame(self, mission_id: str) -> VideoFrame | None:
        rows = self._db.query("SELECT * FROM video_frames WHERE mission_id = ?"
                              " ORDER BY frame_number DESC LIMIT 1", (mission_id,))
        return self._to_frame(rows[0]) if rows else None

    def for_mission(self, mission_id: str) -> list[VideoFrame]:
        rows = self._db.query("SELECT * FROM video_frames WHERE mission_id = ? ORDER BY frame_number",
                              (mission_id,))
        return [self._to_frame(r) for r in rows]

    def search(self, *, mission_id: str | None = None, start: datetime | None = None,
               end: datetime | None = None, location_id: str | None = None, text: str | None = None,
               limit: int = DEFAULT_PAGE_SIZE, offset: int = 0) -> Page[VideoFrame]:
        check_page(limit, offset)
        where: list[str] = ["1=1"]
        args: list[Any] = []
        if mission_id:
            where.append("mission_id = ?")
            args.append(mission_id)
        if start:
            where.append("timestamp >= ?")
            args.append(_site_time(start))
        if end:
            where.append("timestamp <= ?")
            args.append(_site_time(end))
        if location_id:
            where.append("location_id = ?")
            args.append(location_id)
        if text and text.strip():
            where.append("description LIKE ? ESCAPE '\\'")
            args.append(_like_pattern(text.strip()))
        clause = " AND ".join(where)
        total = int(self._db.scalar(f"SELECT COUNT(*) FROM video_frames WHERE {clause}", args))
        rows = self._db.query(f"SELECT * FROM video_frames WHERE {clause}"
                              " ORDER BY timestamp, mission_id, frame_number LIMIT ? OFFSET ?",
                              [*args, limit, offset])
        return Page(tuple(self._to_frame(r) for r in rows), total, limit, offset)

    @staticmethod
    def _to_frame(row: sqlite3.Row) -> VideoFrame:
        fid = row["frame_id"]
        frame = _rebuild(VideoFrame, {
            "mission_id": row["mission_id"], "frame_number": row["frame_number"],
            "timestamp": _parse_time(row["timestamp"], "frame", fid), "description": row["description"],
            "source_id": row["source_id"], "location_id": row["location_id"],
            "image_reference": row["image_reference"], "telemetry_reference": row["telemetry_reference"],
            "processing_status": row["processing_status"],
            "metadata": _parse_metadata(row["metadata"], "frame", fid),
        }, "frame", fid)
        if frame.frame_id != fid:
            raise DataIntegrityError(f"Stored frame {fid} does not match its mission and frame number.")
        return frame


# ------------------------------------------------------------------ telemetry
_TELEMETRY_COLUMNS = ("mission_id", "sequence", "drone_id", "timestamp", "latitude", "longitude",
                      "altitude_m", "heading_deg", "speed_mps", "battery_pct", "location_id")


def _to_telemetry(row: sqlite3.Row) -> TelemetryRecord:
    tid = row["telemetry_id"]
    data: dict[str, Any] = {c: row[c] for c in _TELEMETRY_COLUMNS}
    data["timestamp"] = _parse_time(row["timestamp"], "telemetry", tid)
    data["metadata"] = _parse_metadata(row["metadata"], "telemetry", tid)
    record = _rebuild(TelemetryRecord, data, "telemetry", tid)
    if record.telemetry_id != tid:
        raise DataIntegrityError(f"Stored telemetry {tid} does not match its mission and sequence.")
    return record


def _telemetry_by_ids(db: SQLiteDatabase, ids: Sequence[str]) -> dict[str, TelemetryRecord]:
    found: dict[str, TelemetryRecord] = {}
    unique = list(dict.fromkeys(ids))
    for chunk in _chunks(unique):
        marks = ",".join("?" * len(chunk))
        for row in db.query(f"SELECT * FROM telemetry WHERE telemetry_id IN ({marks})", chunk):
            record = _to_telemetry(row)
            found[record.telemetry_id] = record
    return found


class SQLiteTelemetryRepository:
    def __init__(self, db: SQLiteDatabase) -> None:
        self._db = db

    def add_many(self, records: Sequence[TelemetryRecord]) -> None:
        if not records:
            return
        now = self._db.now_iso()
        rows = [(r.telemetry_id, r.mission_id, r.sequence, r.drone_id, _site_time(r.timestamp), r.latitude,
                 r.longitude, r.altitude_m, r.heading_deg, r.speed_mps, r.battery_pct, r.location_id,
                 _metadata(r.metadata), now) for r in records]
        try:
            with self._db.write() as tx:
                tx.executemany(
                    "INSERT INTO telemetry(telemetry_id, mission_id, sequence, drone_id, timestamp,"
                    " latitude, longitude, altitude_m, heading_deg, speed_mps, battery_pct, location_id,"
                    " metadata, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
        except sqlite3.IntegrityError as exc:
            raise _integrity(exc, f"Telemetry batch for mission {records[0].mission_id}") from None

    def get_many(self, telemetry_ids: Sequence[str]) -> dict[str, TelemetryRecord]:
        return _telemetry_by_ids(self._db, telemetry_ids)

    def for_mission(self, mission_id: str) -> list[TelemetryRecord]:
        rows = self._db.query("SELECT * FROM telemetry WHERE mission_id = ? ORDER BY timestamp, sequence",
                              (mission_id,))
        return [_to_telemetry(r) for r in rows]

    def page(self, mission_id: str, start: datetime | None = None, end: datetime | None = None,
             limit: int = DEFAULT_PAGE_SIZE, offset: int = 0) -> Page[TelemetryRecord]:
        check_page(limit, offset)
        where: list[str] = ["mission_id = ?"]
        args: list[Any] = [mission_id]
        if start:
            where.append("timestamp >= ?")
            args.append(_site_time(start))
        if end:
            where.append("timestamp <= ?")
            args.append(_site_time(end))
        clause = " AND ".join(where)
        total = int(self._db.scalar(f"SELECT COUNT(*) FROM telemetry WHERE {clause}", args))
        rows = self._db.query(f"SELECT * FROM telemetry WHERE {clause} ORDER BY timestamp, sequence"
                              " LIMIT ? OFFSET ?", [*args, limit, offset])
        return Page(tuple(_to_telemetry(r) for r in rows), total, limit, offset)

    def count(self, mission_id: str) -> int:
        return int(self._db.scalar("SELECT COUNT(*) FROM telemetry WHERE mission_id = ?", (mission_id,)))


# ------------------------------------------------------------------ correlation
class SQLiteCorrelationRepository:
    def __init__(self, db: SQLiteDatabase) -> None:
        self._db = db

    def replace_for_mission(self, mission_id: str, links: Sequence[FrameTelemetryLink]) -> None:
        if any(link.mission_id != mission_id for link in links):
            raise ValueError("every correlation must belong to the mission being replaced")
        now = self._db.now_iso()
        rows = [(link.frame_id, mission_id, link.correlation.telemetry_id, link.quality.value,
                 link.correlation.offset_seconds, int(link.correlation.location_conflict),
                 link.correlation.note, link.tolerance_seconds, now) for link in links]
        try:
            with self._db.write() as tx:
                tx.execute("DELETE FROM frame_telemetry WHERE mission_id = ?", (mission_id,))
                tx.executemany(
                    "INSERT INTO frame_telemetry(frame_id, mission_id, telemetry_id, match_quality,"
                    " time_difference_seconds, location_conflict, note, tolerance_seconds, correlated_at)"
                    " VALUES (?,?,?,?,?,?,?,?,?)", rows)
        except sqlite3.IntegrityError as exc:
            raise _integrity(exc, f"Correlation results for mission {mission_id}") from None

    def for_frames(self, frame_ids: Sequence[str]) -> dict[str, FrameTelemetryLink]:
        rows: list[sqlite3.Row] = []
        for chunk in _chunks(list(dict.fromkeys(frame_ids))):
            marks = ",".join("?" * len(chunk))
            rows.extend(self._db.query(f"SELECT * FROM frame_telemetry WHERE frame_id IN ({marks})", chunk))
        telemetry = _telemetry_by_ids(self._db, [r["telemetry_id"] for r in rows if r["telemetry_id"]])
        return {r["frame_id"]: self._to_link(r, telemetry) for r in rows}

    def quality_counts(self, mission_id: str) -> dict[CorrelationQuality, int]:
        rows = self._db.query("SELECT match_quality, COUNT(*) AS n FROM frame_telemetry"
                              " WHERE mission_id = ? GROUP BY match_quality", (mission_id,))
        counts = dict.fromkeys(CorrelationQuality, 0)
        counts.update({CorrelationQuality(r["match_quality"]): int(r["n"]) for r in rows})
        return counts

    @staticmethod
    def _to_link(row: sqlite3.Row, telemetry: dict[str, TelemetryRecord]) -> FrameTelemetryLink:
        fid = row["frame_id"]
        try:
            quality = CorrelationQuality(row["match_quality"])
        except ValueError:
            raise DataIntegrityError(f"Stored correlation for {fid} has an unknown quality.") from None
        record = telemetry.get(row["telemetry_id"]) if row["telemetry_id"] else None
        if (quality is CorrelationQuality.MISSING) != (record is None):
            raise DataIntegrityError(f"Stored correlation for {fid} is inconsistent with its telemetry.")
        if record is not None and record.mission_id != row["mission_id"]:
            raise DataIntegrityError(f"Stored correlation for {fid} points at another mission's telemetry.")
        return FrameTelemetryLink(
            frame_id=fid, mission_id=row["mission_id"],
            correlation=TelemetryCorrelation(quality, record, row["time_difference_seconds"],
                                             bool(row["location_conflict"]), row["note"]),
            tolerance_seconds=float(row["tolerance_seconds"]),
            correlated_at=_parse_time(row["correlated_at"], "correlation", fid))
