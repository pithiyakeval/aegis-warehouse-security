"""SQLite storage of mission security analyses (schema v4, plus the v5 provenance:
notifications, rule basis and perception modality). Implements ``MissionAnalysisRepository``.

``add`` writes a whole analysis in ONE transaction, using ``SQLiteDatabase.write()``,
which starts with ``BEGIN IMMEDIATE``. The "already analysed?" check and every
insert run under that write lock, so two processes cannot both store an analysis
of the same mission, and any failure rolls everything back. The primary key on
``mission_analyses`` enforces one analysis per mission as well.

Reads are validated through the domain model, whose validator checks the whole
evidence chain. A corrupt or tampered row raises ``DataIntegrityError`` instead
of reaching the application as a plausible-looking record.
"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from typing import Any

from pydantic import ValidationError

from aegis.core.exceptions import DataIntegrityError, DuplicateRecordError, RecordNotFoundError
from aegis.domain.incidents.records import MissionSecurityAnalysis
from aegis.domain.security_rules.entities import Level
from aegis.infrastructure.database.sqlite.database import SQLiteDatabase


def _iso(dt: datetime) -> str:
    """Naive site-local time -> fixed-width ISO text, as in the v2 tables."""
    if dt.tzinfo is not None:
        raise ValueError("site-local timestamps must be naive")
    return dt.isoformat(timespec="microseconds")


def _json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _integrity(exc: sqlite3.IntegrityError, what: str) -> Exception:
    message = str(exc)
    if "UNIQUE" in message or "PRIMARY KEY" in message:
        return DuplicateRecordError(f"{what} is already stored; nothing was written.")
    if "FOREIGN KEY" in message:
        return RecordNotFoundError(f"{what} refers to a missing mission, frame or telemetry record; "
                                   "nothing was written.")
    return DataIntegrityError(f"{what} violates a database constraint ({message}); nothing was written.")


# ---------------------------------------------------------------- row -> record fields
# Shared with the evidence repository, so every reader builds records the same way.

def detection_fields(r: sqlite3.Row) -> dict[str, Any]:
    return {"object_type": r["object_type"], "label": r["label"], "colour": r["colour"],
            "activity": r["activity"], "unidentified": bool(r["unidentified"])}


def frame_fields(r: sqlite3.Row, detections: list[dict[str, Any]]) -> dict[str, Any]:
    return {"frame_id": r["frame_id"], "mission_id": r["mission_id"],
            "timestamp": datetime.fromisoformat(r["timestamp"]), "location_id": r["location_id"],
            "telemetry_quality": r["telemetry_quality"], "telemetry_id": r["telemetry_id"],
            "telemetry_offset_seconds": r["telemetry_offset_seconds"], "battery_pct": r["battery_pct"],
            "altitude_m": r["altitude_m"], "detections": detections,
            "unavailable_rules": json.loads(r["unavailable_rules"])}


def hit_fields(r: sqlite3.Row) -> dict[str, Any]:
    return {"hit_id": r["hit_id"], "mission_id": r["mission_id"], "frame_id": r["frame_id"],
            "ordinal": r["ordinal"], "rule_id": r["rule_id"], "rule_name": r["rule_name"],
            "level": Level[r["level"]], "title": r["title"], "reason": r["reason"],
            "recommendation": r["recommendation"], "timestamp": datetime.fromisoformat(r["timestamp"]),
            "location": r["location"], "incident_key": r["incident_key"]}


def incident_fields(r: sqlite3.Row, evidence_hit_ids: list[str]) -> dict[str, Any]:
    return {"incident_id": r["incident_id"], "mission_id": r["mission_id"], "ordinal": r["ordinal"],
            "incident_key": r["incident_key"], "location": r["location"], "level": Level[r["level"]],
            "title": r["title"], "reason": r["reason"], "recommendation": r["recommendation"],
            "opened_at": datetime.fromisoformat(r["opened_at"]),
            "last_seen": datetime.fromisoformat(r["last_seen"]), "auto_status": r["auto_status"],
            "closed_at": datetime.fromisoformat(r["closed_at"]) if r["closed_at"] else None,
            "rule_ids": json.loads(r["rule_ids"]), "evidence_hit_ids": evidence_hit_ids}


def basis_fields(r: sqlite3.Row) -> dict[str, Any]:
    return {"hit_id": r["hit_id"], "ordinal": r["ordinal"], "kind": r["kind"], "frame_id": r["frame_id"],
            "detection_ordinal": r["detection_ordinal"], "telemetry_id": r["telemetry_id"],
            "facts": json.loads(r["facts"])}


def notification_fields(r: sqlite3.Row) -> dict[str, Any]:
    return {"notification_id": r["notification_id"], "incident_id": r["incident_id"],
            "mission_id": r["mission_id"], "ordinal": r["ordinal"], "kind": r["kind"],
            "level": Level[r["level"]], "title": r["title"], "reason": r["reason"],
            "recommendation": r["recommendation"], "timestamp": datetime.fromisoformat(r["timestamp"]),
            "hit_id": r["hit_id"], "frame_id": r["frame_id"]}


class SQLiteMissionAnalysisRepository:
    def __init__(self, db: SQLiteDatabase) -> None:
        self._db = db

    # ------------------------------------------------------------------ write
    def add(self, analysis: MissionSecurityAnalysis) -> MissionSecurityAnalysis:
        mission_id = analysis.mission_id
        try:
            with self._db.write() as tx:
                found = tx.execute("SELECT 1 FROM mission_analyses WHERE mission_id = ?", (mission_id,))
                if found.fetchone():
                    raise DuplicateRecordError(
                        f"Mission {mission_id} already has a stored analysis; nothing was written.")
                self._insert(tx, analysis, self._db.now_iso())
        except sqlite3.IntegrityError as exc:
            raise _integrity(exc, f"The analysis of mission {mission_id}") from None
        stored = self.get(mission_id)
        if stored is None:                       # pragma: no cover - committed just above
            raise DataIntegrityError(f"The analysis of mission {mission_id} was not found after storing it.")
        return stored

    @staticmethod
    def _insert(tx: sqlite3.Connection, a: MissionSecurityAnalysis, analysed_at: str) -> None:
        mid = a.mission_id
        tx.execute(
            "INSERT INTO mission_analyses(mission_id, analysis_version, config_fingerprint,"
            " evidence_fingerprint, reader, settings, frame_count, detection_count, hit_count,"
            " incident_count, analysed_at, perception_modality) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (mid, a.analysis_version, a.config_fingerprint, a.evidence_fingerprint, a.reader,
             _json(a.settings), len(a.frames), a.detection_count, len(a.hits), len(a.incidents), analysed_at,
             a.perception_modality.value))
        tx.executemany(
            "INSERT INTO analysed_frames(frame_id, mission_id, timestamp, location_id, telemetry_quality,"
            " telemetry_id, telemetry_offset_seconds, battery_pct, altitude_m, unavailable_rules)"
            " VALUES (?,?,?,?,?,?,?,?,?,?)",
            [(f.frame_id, mid, _iso(f.timestamp), f.location_id, f.telemetry_quality.value, f.telemetry_id,
              f.telemetry_offset_seconds, f.battery_pct, f.altitude_m, _json(list(f.unavailable_rules)))
             for f in a.frames])
        tx.executemany(
            "INSERT INTO frame_detections(frame_id, ordinal, object_type, label, colour, activity,"
            " unidentified) VALUES (?,?,?,?,?,?,?)",
            [(f.frame_id, n, d.object_type, d.label, d.colour, d.activity, int(d.unidentified))
             for f in a.frames for n, d in enumerate(f.detections, start=1)])
        tx.executemany(
            "INSERT INTO mission_incidents(incident_id, mission_id, ordinal, incident_key, location, level,"
            " title, reason, recommendation, opened_at, last_seen, auto_status, closed_at, rule_ids)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            [(i.incident_id, mid, i.ordinal, i.incident_key, i.location, i.level.name, i.title, i.reason,
              i.recommendation, _iso(i.opened_at), _iso(i.last_seen), i.auto_status.value,
              _iso(i.closed_at) if i.closed_at else None, _json(list(i.rule_ids)))
             for i in a.incidents])
        tx.executemany(
            "INSERT INTO rule_hits(hit_id, frame_id, mission_id, ordinal, rule_id, rule_name, level, title,"
            " reason, recommendation, incident_key, location, timestamp) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            [(h.hit_id, h.frame_id, mid, h.ordinal, h.rule_id, h.rule_name, h.level.name, h.title, h.reason,
              h.recommendation, h.incident_key, h.location, _iso(h.timestamp))
             for h in a.hits])
        tx.executemany(
            "INSERT INTO incident_evidence(incident_id, hit_id, mission_id, ordinal) VALUES (?,?,?,?)",
            [(i.incident_id, hit_id, mid, n)
             for i in a.incidents for n, hit_id in enumerate(i.evidence_hit_ids, start=1)])
        tx.executemany(
            "INSERT INTO rule_hit_basis(hit_id, ordinal, kind, frame_id, detection_ordinal, telemetry_id,"
            " facts) VALUES (?,?,?,?,?,?,?)",
            [(b.hit_id, b.ordinal, b.kind.value, b.frame_id, b.detection_ordinal, b.telemetry_id,
              _json(b.facts)) for b in a.basis])
        tx.executemany(
            "INSERT INTO incident_notifications(notification_id, incident_id, mission_id, ordinal, kind,"
            " level, title, reason, recommendation, timestamp, hit_id, frame_id)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            [(n.notification_id, n.incident_id, mid, n.ordinal, n.kind.value, n.level.name, n.title,
              n.reason, n.recommendation, _iso(n.timestamp), n.hit_id, n.frame_id)
             for n in a.notifications])

    # ------------------------------------------------------------------ read
    def get(self, mission_id: str) -> MissionSecurityAnalysis | None:
        head = self._db.query("SELECT * FROM mission_analyses WHERE mission_id = ?", (mission_id,))
        if not head:
            return None
        try:
            analysis, counts = self._rebuild(mission_id, head[0])
        except ValidationError as exc:
            fields = ", ".join(".".join(str(p) for p in e["loc"]) or "record" for e in exc.errors())
            raise DataIntegrityError(
                f"The stored analysis of mission {mission_id} failed validation ({fields}).") from None
        except (ValueError, KeyError, TypeError):
            raise DataIntegrityError(
                f"The stored analysis of mission {mission_id} has an unreadable value.") from None
        stored_counts = (head[0]["frame_count"], head[0]["detection_count"], head[0]["hit_count"],
                         head[0]["incident_count"])
        if counts != stored_counts:
            raise DataIntegrityError(
                f"The stored analysis of mission {mission_id} does not match its counts.")
        return analysis

    def _rebuild(self, mission_id: str,
                 head: sqlite3.Row) -> tuple[MissionSecurityAnalysis, tuple[int, int, int, int]]:
        args = (mission_id,)
        detections: dict[str, list[dict[str, Any]]] = {}
        for r in self._db.query(
                "SELECT d.* FROM frame_detections d JOIN analysed_frames f ON f.frame_id = d.frame_id"
                " WHERE f.mission_id = ? ORDER BY d.frame_id, d.ordinal", args):
            detections.setdefault(r["frame_id"], []).append(detection_fields(r))
        frames = [
            frame_fields(r, detections.get(r["frame_id"], []))
            # frame IDs of one mission share a prefix: (length, text) order is frame-number order
            for r in self._db.query("SELECT * FROM analysed_frames WHERE mission_id = ?"
                                    " ORDER BY timestamp, length(frame_id), frame_id", args)]
        position = {f["frame_id"]: n for n, f in enumerate(frames)}
        hit_rows = sorted(self._db.query("SELECT * FROM rule_hits WHERE mission_id = ?", args),
                          key=lambda r: (position.get(r["frame_id"], -1), r["ordinal"]))
        hits = [hit_fields(r) for r in hit_rows]
        evidence: dict[str, list[str]] = {}
        for r in self._db.query("SELECT incident_id, hit_id FROM incident_evidence WHERE mission_id = ?"
                                " ORDER BY incident_id, ordinal", args):
            evidence.setdefault(r["incident_id"], []).append(r["hit_id"])
        incidents = [
            incident_fields(r, evidence.get(r["incident_id"], []))
            for r in self._db.query(
                "SELECT * FROM mission_incidents WHERE mission_id = ? ORDER BY ordinal", args)]
        hit_position = {h["hit_id"]: n for n, h in enumerate(hits)}
        basis = [
            basis_fields(r)
            for r in sorted(self._db.query(
                "SELECT b.* FROM rule_hit_basis b JOIN rule_hits h ON h.hit_id = b.hit_id"
                " WHERE h.mission_id = ?", args),
                key=lambda r: (hit_position.get(r["hit_id"], -1), r["ordinal"]))]
        notifications = [
            notification_fields(r)
            for r in self._db.query(
                "SELECT n.* FROM incident_notifications n"
                " JOIN mission_incidents i ON i.incident_id = n.incident_id"
                " WHERE n.mission_id = ? ORDER BY i.ordinal, n.ordinal", args)]
        analysis = MissionSecurityAnalysis.model_validate({
            "mission_id": head["mission_id"], "analysis_version": head["analysis_version"],
            "config_fingerprint": head["config_fingerprint"],
            "evidence_fingerprint": head["evidence_fingerprint"], "reader": head["reader"],
            "settings": json.loads(head["settings"]),
            "analysed_at": datetime.fromisoformat(head["analysed_at"]),
            "perception_modality": head["perception_modality"],
            "frames": frames, "hits": hits, "incidents": incidents,
            "basis": basis, "notifications": notifications})
        counts = (len(analysis.frames), analysis.detection_count, len(analysis.hits), len(analysis.incidents))
        return analysis, counts
