"""SQLite evidence read side (Phase 1). Implements ``EvidenceRepository``.

Read-only: nothing here writes. Every record is rebuilt through its domain model,
so a corrupt row raises ``DataIntegrityError`` instead of being served.

The mission timeline is DERIVED, never stored: ``events`` is one ``UNION ALL``
query over the stored records (mission lifecycle, video frames, detections, rule
hits, incidents, notifications, review audit rows). It is ordered in SQL exactly as
``aegis.domain.evidence.event_sort_key`` orders events, and paged there, so the
timeline of a long mission is never loaded whole.
"""
from __future__ import annotations

import sqlite3
from collections.abc import Iterator, Sequence
from datetime import datetime
from typing import Any, TypeVar

from pydantic import BaseModel, ValidationError

from aegis.core.exceptions import DataIntegrityError
from aegis.core.pagination import DEFAULT_PAGE_SIZE, Page, check_page
from aegis.domain.evidence import (
    EVENT_RANK,
    KIND_RANK,
    PERSISTED_KINDS,
    AuditEntry,
    DataSource,
    EventKind,
    EventQuery,
    EvidenceEntry,
    EvidenceEvent,
    EvidenceKind,
    EvidenceQuery,
    PerceptionModality,
    Provenance,
    audit_id_for,
    candidate_refs,
)
from aegis.domain.incidents.records import (
    AnalysedFrame,
    AnalysisHeader,
    HitBasisRecord,
    IncidentAutoStatus,
    IncidentNotificationRecord,
    MissionIncidentRecord,
    RuleHitRecord,
)
from aegis.domain.incidents.review import AuditEvent
from aegis.domain.security_rules.entities import Level
from aegis.infrastructure.database.sqlite.analysis_repository import (
    basis_fields,
    detection_fields,
    frame_fields,
    hit_fields,
    incident_fields,
    notification_fields,
)
from aegis.infrastructure.database.sqlite.database import SQLiteDatabase
from aegis.infrastructure.database.sqlite.video_repositories import _like_pattern

M = TypeVar("M", bound=BaseModel)

SEP = "\x1f"               # separates IDs inside one column; never part of an ID
ANALYSIS_PRODUCER = "mission-analysis"
INGESTION_PRODUCER = "video-ingestion"

# Which table holds each persisted kind, and how its ID column is named.
_KIND_TABLE: dict[EvidenceKind, tuple[str, str]] = {
    EvidenceKind.MISSION: ("missions", "mission_id"),
    EvidenceKind.FRAME: ("video_frames", "frame_id"),
    EvidenceKind.TELEMETRY: ("telemetry", "telemetry_id"),
    EvidenceKind.RULE_HIT: ("rule_hits", "hit_id"),
    EvidenceKind.INCIDENT: ("mission_incidents", "incident_id"),
    EvidenceKind.NOTIFICATION: ("incident_notifications", "notification_id"),
}


def _build(model: type[M], fields: dict[str, Any], what: str) -> M:
    try:
        return model.model_validate(fields)
    except ValidationError:
        raise DataIntegrityError(f"The stored {what} failed validation.") from None


def _rank(kind: EventKind) -> int:
    return EVENT_RANK[kind]


# One SELECT per event kind; every branch yields the same columns:
#   kind, occurred_at, recorded_at, rank, seq, subject_id, refs, summary
# refs is the subject followed by every other source ID, separated by SEP.
_EVENT_BRANCHES: dict[EventKind, str] = {
    EventKind.MISSION_STARTED: f"""
        SELECT 'MISSION_STARTED', m.started_at, NULL, {_rank(EventKind.MISSION_STARTED)}, 0, m.mission_id,
               m.mission_id, 'Mission started: ' || m.mission_name
        FROM missions m WHERE m.mission_id = :m AND m.started_at IS NOT NULL""",
    EventKind.MISSION_COMPLETED: f"""
        SELECT 'MISSION_COMPLETED', m.ended_at, NULL, {_rank(EventKind.MISSION_COMPLETED)}, 0, m.mission_id,
               m.mission_id, 'Mission completed'
        FROM missions m WHERE m.mission_id = :m AND m.status = 'COMPLETED' AND m.ended_at IS NOT NULL""",
    EventKind.MISSION_FAILED: f"""
        SELECT 'MISSION_FAILED', m.ended_at, NULL, {_rank(EventKind.MISSION_FAILED)}, 0, m.mission_id,
               m.mission_id, 'Mission failed: ' || COALESCE(m.failure_reason, 'no reason recorded')
        FROM missions m WHERE m.mission_id = :m AND m.status = 'FAILED' AND m.ended_at IS NOT NULL""",
    EventKind.FRAME: f"""
        SELECT 'FRAME', f.timestamp, f.created_at, {_rank(EventKind.FRAME)}, f.frame_number, f.frame_id,
               f.frame_id || COALESCE(:sep || ft.telemetry_id, ''),
               'Frame ' || f.frame_number || ' at ' || COALESCE(f.location_id, 'an unreported location')
               || ' (telemetry ' || COALESCE(ft.match_quality, 'not correlated') || ')'
        FROM video_frames f LEFT JOIN frame_telemetry ft ON ft.frame_id = f.frame_id
        WHERE f.mission_id = :m""",
    EventKind.DETECTION: f"""
        SELECT 'DETECTION', af.timestamp, ma.analysed_at, {_rank(EventKind.DETECTION)}, d.ordinal,
               d.frame_id || '-D' || printf('%02d', d.ordinal),
               d.frame_id || '-D' || printf('%02d', d.ordinal) || :sep || d.frame_id,
               'Detected ' || TRIM(COALESCE(d.colour || ' ', '') || d.label) || ' (' || d.object_type
               || CASE WHEN d.unidentified THEN ', unidentified' ELSE '' END || ') in the frame text'
        FROM frame_detections d
        JOIN analysed_frames af ON af.frame_id = d.frame_id
        JOIN mission_analyses ma ON ma.mission_id = af.mission_id
        WHERE af.mission_id = :m""",
    EventKind.RULE_HIT: f"""
        SELECT 'RULE_HIT', h.timestamp, ma.analysed_at, {_rank(EventKind.RULE_HIT)}, h.ordinal, h.hit_id,
               h.hit_id || :sep || h.frame_id || COALESCE(:sep || ie.incident_id, '')
               || COALESCE((SELECT group_concat(ref, :sep) FROM (
                    SELECT :sep || CASE WHEN b.detection_ordinal IS NOT NULL
                                        THEN b.frame_id || '-D' || printf('%02d', b.detection_ordinal)
                                        ELSE b.telemetry_id END AS ref
                    FROM rule_hit_basis b WHERE b.hit_id = h.hit_id ORDER BY b.ordinal)), ''),
               'Rule ' || h.rule_id || ' (' || h.level || '): ' || h.title
        FROM rule_hits h
        JOIN mission_analyses ma ON ma.mission_id = h.mission_id
        LEFT JOIN incident_evidence ie ON ie.hit_id = h.hit_id
        WHERE h.mission_id = :m""",
    EventKind.INCIDENT_OPENED: f"""
        SELECT 'INCIDENT_OPENED', i.opened_at, ma.analysed_at, {_rank(EventKind.INCIDENT_OPENED)}, i.ordinal,
               i.incident_id,
               i.incident_id || COALESCE(:sep || (SELECT ie.hit_id FROM incident_evidence ie
                                                  WHERE ie.incident_id = i.incident_id
                                                  AND ie.ordinal = 1), ''),
               'Incident ' || i.incident_id || ' opened at ' || i.location
        FROM mission_incidents i JOIN mission_analyses ma ON ma.mission_id = i.mission_id
        WHERE i.mission_id = :m""",
    EventKind.NOTIFICATION: f"""
        SELECT 'NOTIFICATION', n.timestamp, ma.analysed_at, {_rank(EventKind.NOTIFICATION)},
               (SELECT i.ordinal FROM mission_incidents i WHERE i.incident_id = n.incident_id),
               n.notification_id,
               n.notification_id || :sep || n.incident_id || :sep || n.hit_id || :sep || n.frame_id,
               n.kind || ' notification (' || n.level || '): ' || n.title
        FROM incident_notifications n JOIN mission_analyses ma ON ma.mission_id = n.mission_id
        WHERE n.mission_id = :m""",
    EventKind.INCIDENT_CLOSED: f"""
        SELECT 'INCIDENT_CLOSED', i.closed_at, ma.analysed_at, {_rank(EventKind.INCIDENT_CLOSED)}, i.ordinal,
               i.incident_id,
               i.incident_id || COALESCE(:sep || (SELECT ie.hit_id FROM incident_evidence ie
                                                  WHERE ie.incident_id = i.incident_id
                                                  ORDER BY ie.ordinal DESC LIMIT 1), ''),
               'Incident ' || i.incident_id || ' closed automatically after its quiet period '
               || '(automatic status, not a review decision)'
        FROM mission_incidents i JOIN mission_analyses ma ON ma.mission_id = i.mission_id
        WHERE i.mission_id = :m AND i.closed_at IS NOT NULL""",
    EventKind.REVIEW_ACTION: f"""
        SELECT 'REVIEW_ACTION', NULL, a.created_at, {_rank(EventKind.REVIEW_ACTION)}, a.id,
               'AUD-' || a.id, 'AUD-' || a.id || :sep || a.incident_reference,
               'Review: ' || a.action || ' by ' || a.actor || ' (' || a.detail || ')'
        FROM incident_audit a
        WHERE a.incident_reference IN (SELECT incident_id FROM mission_incidents WHERE mission_id = :m)""",
}

# The evidence registry: one SELECT per persisted kind; every branch yields the same columns:
#   evidence_id, kind, mission_id, frame_id, incident_id, occurred_at, recorded_at, location,
#   level, summary, rank
# {MISSION} is replaced by the branch's mission filter (or 1=1). Derived kinds exist only with a
# stored analysis, whose time is their recorded_at.
_ENTRY_BRANCHES: dict[EvidenceKind, tuple[str, str]] = {
    EvidenceKind.MISSION: ("m.mission_id", f"""
        SELECT m.mission_id, 'MISSION', m.mission_id, NULL, NULL, m.started_at, m.created_at, NULL, NULL,
               m.mission_name, {KIND_RANK[EvidenceKind.MISSION]}
        FROM missions m WHERE {{MISSION}}"""),
    EvidenceKind.FRAME: ("f.mission_id", f"""
        SELECT f.frame_id, 'FRAME', f.mission_id, f.frame_id, NULL, f.timestamp, f.created_at, f.location_id,
               NULL, f.description, {KIND_RANK[EvidenceKind.FRAME]}
        FROM video_frames f WHERE {{MISSION}}"""),
    EvidenceKind.TELEMETRY: ("t.mission_id", f"""
        SELECT t.telemetry_id, 'TELEMETRY', t.mission_id, NULL, NULL, t.timestamp, t.created_at,
               t.location_id,
               NULL, 'Telemetry record ' || t.sequence || ' from ' || t.drone_id,
               {KIND_RANK[EvidenceKind.TELEMETRY]}
        FROM telemetry t WHERE {{MISSION}}"""),
    EvidenceKind.DETECTION: ("af.mission_id", f"""
        SELECT d.frame_id || '-D' || printf('%02d', d.ordinal), 'DETECTION', af.mission_id, d.frame_id, NULL,
               af.timestamp, ma.analysed_at, af.location_id, NULL,
               'Detected ' || TRIM(COALESCE(d.colour || ' ', '') || d.label) || ' (' || d.object_type
               || CASE WHEN d.unidentified THEN ', unidentified' ELSE '' END || ') in the frame text',
               {KIND_RANK[EvidenceKind.DETECTION]}
        FROM frame_detections d
        JOIN analysed_frames af ON af.frame_id = d.frame_id
        JOIN mission_analyses ma ON ma.mission_id = af.mission_id
        WHERE {{MISSION}}"""),
    EvidenceKind.RULE_HIT: ("h.mission_id", f"""
        SELECT h.hit_id, 'RULE_HIT', h.mission_id, h.frame_id, ie.incident_id, h.timestamp,
               ma.analysed_at, h.location, h.level,
               'Rule ' || h.rule_id || ': ' || h.title, {KIND_RANK[EvidenceKind.RULE_HIT]}
        FROM rule_hits h
        JOIN mission_analyses ma ON ma.mission_id = h.mission_id
        LEFT JOIN incident_evidence ie ON ie.hit_id = h.hit_id
        WHERE {{MISSION}}"""),
    EvidenceKind.INCIDENT: ("i.mission_id", f"""
        SELECT i.incident_id, 'INCIDENT', i.mission_id, NULL, i.incident_id, i.opened_at, ma.analysed_at,
               i.location, i.level, i.title, {KIND_RANK[EvidenceKind.INCIDENT]}
        FROM mission_incidents i JOIN mission_analyses ma ON ma.mission_id = i.mission_id
        WHERE {{MISSION}}"""),
    EvidenceKind.NOTIFICATION: ("n.mission_id", f"""
        SELECT n.notification_id, 'NOTIFICATION', n.mission_id, n.frame_id, n.incident_id, n.timestamp,
               ma.analysed_at, h.location, n.level, n.kind || ' notification: ' || n.title,
               {KIND_RANK[EvidenceKind.NOTIFICATION]}
        FROM incident_notifications n
        JOIN mission_analyses ma ON ma.mission_id = n.mission_id
        LEFT JOIN rule_hits h ON h.hit_id = n.hit_id
        WHERE {{MISSION}}"""),
    # review actions on mission incidents (a dashboard-session incident is not mission evidence)
    EvidenceKind.AUDIT: ("i.mission_id", f"""
        SELECT 'AUD-' || a.id, 'AUDIT', i.mission_id, NULL, a.incident_reference, NULL, a.created_at, NULL,
               NULL, 'Review: ' || a.action || ' by ' || a.actor || ' (' || a.detail || ')',
               {KIND_RANK[EvidenceKind.AUDIT]}
        FROM incident_audit a JOIN mission_incidents i ON i.incident_id = a.incident_reference
        WHERE {{MISSION}}"""),
}

_ANALYSIS_KINDS = frozenset({EventKind.DETECTION, EventKind.RULE_HIT, EventKind.INCIDENT_OPENED,
                             EventKind.NOTIFICATION, EventKind.INCIDENT_CLOSED})


IN_CHUNK = 500          # bound on the parameters of one IN (...) list


def _chunks(values: Sequence[str]) -> Iterator[list[str]]:
    unique = list(dict.fromkeys(values))
    for start in range(0, len(unique), IN_CHUNK):
        yield unique[start:start + IN_CHUNK]


class SQLiteEvidenceRepository:
    def __init__(self, db: SQLiteDatabase) -> None:
        self._db = db

    # ------------------------------------------------------------------ existence
    def exists(self, kind: EvidenceKind, evidence_id: str) -> bool:
        return self.mission_of(kind, evidence_id) is not None or (
            kind is EvidenceKind.AUDIT and self.audit_entry(evidence_id) is not None)

    def mission_of(self, kind: EvidenceKind, evidence_id: str) -> str | None:
        if kind in _KIND_TABLE:
            table, column = _KIND_TABLE[kind]
            value = self._db.scalar(f"SELECT mission_id FROM {table} WHERE {column} = ?", (evidence_id,))
            return str(value) if value is not None else None
        if kind is EvidenceKind.DETECTION:
            ref = next((r for r in candidate_refs(evidence_id) if r.kind is kind), None)
            if ref is None or ref.parent_id is None or ref.ordinal is None:
                return None
            value = self._db.scalar(
                "SELECT f.mission_id FROM frame_detections d"
                " JOIN analysed_frames f ON f.frame_id = d.frame_id"
                " WHERE d.frame_id = ? AND d.ordinal = ?", (ref.parent_id, ref.ordinal))
            return str(value) if value is not None else None
        if kind is EvidenceKind.AUDIT:
            entry = self.audit_entry(evidence_id)
            if entry is None:
                return None
            value = self._db.scalar("SELECT mission_id FROM mission_incidents WHERE incident_id = ?",
                                    (entry.event.incident_reference,))
            return str(value) if value is not None else None
        return None                       # session-scoped kinds are never persisted

    # ------------------------------------------------------------------ analysis
    _HEADER_SELECT = (
        "SELECT a.*,"
        " (SELECT COUNT(*) FROM incident_notifications n WHERE n.mission_id = a.mission_id) AS n_notes,"
        " (SELECT COUNT(*) FROM rule_hit_basis b JOIN rule_hits h ON h.hit_id = b.hit_id"
        "   WHERE h.mission_id = a.mission_id) AS n_basis"
        " FROM mission_analyses a")

    def analysis_header(self, mission_id: str) -> AnalysisHeader | None:
        rows = self._db.query(f"{self._HEADER_SELECT} WHERE a.mission_id = ?", (mission_id,))
        return self._header(rows[0]) if rows else None

    def analysis_headers(self, mission_ids: Sequence[str]) -> dict[str, AnalysisHeader]:
        """The analysis headers of many missions in one statement per chunk (missions without an
        analysis are absent from the result)."""
        found: dict[str, AnalysisHeader] = {}
        for chunk in _chunks(mission_ids):
            marks = ",".join("?" * len(chunk))
            for r in self._db.query(f"{self._HEADER_SELECT} WHERE a.mission_id IN ({marks})", tuple(chunk)):
                found[r["mission_id"]] = self._header(r)
        return found

    @staticmethod
    def _header(r: sqlite3.Row) -> AnalysisHeader:
        mission_id = r["mission_id"]
        return _build(AnalysisHeader, {
            "mission_id": r["mission_id"], "analysis_version": r["analysis_version"],
            "config_fingerprint": r["config_fingerprint"], "evidence_fingerprint": r["evidence_fingerprint"],
            "reader": r["reader"], "perception_modality": r["perception_modality"],
            "analysed_at": datetime.fromisoformat(r["analysed_at"]), "frame_count": r["frame_count"],
            "detection_count": r["detection_count"], "hit_count": r["hit_count"],
            "incident_count": r["incident_count"], "notification_count": r["n_notes"],
            "basis_count": r["n_basis"]}, f"analysis header of mission {mission_id}")

    # ------------------------------------------------------------------ incidents and hits
    def _evidence_ids(self, incident_ids: Sequence[str]) -> dict[str, list[str]]:
        found: dict[str, list[str]] = {i: [] for i in incident_ids}
        if not incident_ids:
            return found
        marks = ",".join("?" * len(incident_ids))
        for r in self._db.query(f"SELECT incident_id, hit_id FROM incident_evidence WHERE incident_id IN"
                                f" ({marks}) ORDER BY incident_id, ordinal", tuple(incident_ids)):
            found[r["incident_id"]].append(r["hit_id"])
        return found

    def _incidents_from(self, rows: list[sqlite3.Row]) -> list[MissionIncidentRecord]:
        evidence = self._evidence_ids([r["incident_id"] for r in rows])
        return [_build(MissionIncidentRecord, incident_fields(r, evidence[r["incident_id"]]),
                       f"incident {r['incident_id']}") for r in rows]

    def incidents(self, mission_id: str, *, min_level: Level | None = None,
                  auto_status: IncidentAutoStatus | None = None,
                  limit: int = DEFAULT_PAGE_SIZE, offset: int = 0) -> Page[MissionIncidentRecord]:
        check_page(limit, offset)
        where, args = ["mission_id = ?"], [mission_id]
        if min_level is not None:
            allowed = [lv.name for lv in Level if lv >= min_level]
            where.append(f"level IN ({','.join('?' * len(allowed))})")
            args.extend(allowed)
        if auto_status is not None:
            where.append("auto_status = ?")
            args.append(auto_status.value)
        clause = " AND ".join(where)
        total = int(self._db.scalar(f"SELECT COUNT(*) FROM mission_incidents WHERE {clause}", tuple(args)))
        rows = self._db.query(f"SELECT * FROM mission_incidents WHERE {clause} ORDER BY ordinal"
                              " LIMIT ? OFFSET ?", (*args, limit, offset))
        return Page(tuple(self._incidents_from(rows)), total, limit, offset)

    def incidents_for_missions(
        self, mission_ids: Sequence[str]
    ) -> dict[str, tuple[MissionIncidentRecord, ...]]:
        """Every incident of many missions, in opening order per mission: two statements per chunk
        (incidents, then their evidence hit IDs) instead of two per mission."""
        found: dict[str, list[MissionIncidentRecord]] = {m: [] for m in mission_ids}
        for chunk in _chunks(mission_ids):
            marks = ",".join("?" * len(chunk))
            rows = self._db.query(f"SELECT * FROM mission_incidents WHERE mission_id IN ({marks})"
                                  " ORDER BY mission_id, ordinal", tuple(chunk))
            for start in range(0, len(rows), IN_CHUNK):
                for record in self._incidents_from(rows[start:start + IN_CHUNK]):
                    found[record.mission_id].append(record)
        return {m: tuple(items) for m, items in found.items()}

    def incident(self, incident_id: str) -> MissionIncidentRecord | None:
        rows = self._db.query("SELECT * FROM mission_incidents WHERE incident_id = ?", (incident_id,))
        return self._incidents_from(rows)[0] if rows else None

    def incident_of_hit(self, hit_id: str) -> str | None:
        value = self._db.scalar("SELECT incident_id FROM incident_evidence WHERE hit_id = ?", (hit_id,))
        return str(value) if value is not None else None

    def hits(self, *, mission_id: str | None = None, incident_id: str | None = None,
             frame_id: str | None = None, limit: int = DEFAULT_PAGE_SIZE,
             offset: int = 0) -> Page[RuleHitRecord]:
        check_page(limit, offset)
        given = [v for v in (mission_id, incident_id, frame_id) if v is not None]
        if len(given) != 1:
            raise ValueError("filter hits by exactly one of mission, incident or frame")
        if incident_id is not None:
            base = ("FROM rule_hits h JOIN incident_evidence ie ON ie.hit_id = h.hit_id"
                    " WHERE ie.incident_id = ?")
            order = "ie.ordinal"
        else:
            column = "mission_id" if mission_id is not None else "frame_id"
            base = f"FROM rule_hits h JOIN analysed_frames f ON f.frame_id = h.frame_id WHERE h.{column} = ?"
            # frame IDs of one mission share a prefix: (length, text) order is frame-number order
            order = "f.timestamp, length(h.frame_id), h.frame_id, h.ordinal"
        total = int(self._db.scalar(f"SELECT COUNT(*) {base}", (given[0],)))
        rows = self._db.query(f"SELECT h.* {base} ORDER BY {order} LIMIT ? OFFSET ?",
                              (given[0], limit, offset))
        return Page(tuple(_build(RuleHitRecord, hit_fields(r), f"rule hit {r['hit_id']}") for r in rows),
                    total, limit, offset)

    def hit(self, hit_id: str) -> RuleHitRecord | None:
        rows = self._db.query("SELECT * FROM rule_hits WHERE hit_id = ?", (hit_id,))
        return _build(RuleHitRecord, hit_fields(rows[0]), f"rule hit {hit_id}") if rows else None

    # ------------------------------------------------------------------ frames, basis, notifications
    def analysed_frames(self, frame_ids: Sequence[str]) -> dict[str, AnalysedFrame]:
        ids = list(dict.fromkeys(frame_ids))
        if not ids:
            return {}
        marks = ",".join("?" * len(ids))
        detections: dict[str, list[dict[str, Any]]] = {}
        for r in self._db.query(f"SELECT * FROM frame_detections WHERE frame_id IN ({marks})"
                                " ORDER BY frame_id, ordinal", tuple(ids)):
            detections.setdefault(r["frame_id"], []).append(detection_fields(r))
        rows = self._db.query(f"SELECT * FROM analysed_frames WHERE frame_id IN ({marks})", tuple(ids))
        found = {r["frame_id"]: _build(AnalysedFrame, frame_fields(r, detections.get(r["frame_id"], [])),
                                       f"analysed frame {r['frame_id']}") for r in rows}
        return {i: found[i] for i in ids if i in found}

    def hit_basis(self, hit_ids: Sequence[str]) -> dict[str, tuple[HitBasisRecord, ...]]:
        ids = list(dict.fromkeys(hit_ids))
        found: dict[str, list[HitBasisRecord]] = {i: [] for i in ids}
        if ids:
            marks = ",".join("?" * len(ids))
            for r in self._db.query(f"SELECT * FROM rule_hit_basis WHERE hit_id IN ({marks})"
                                    " ORDER BY hit_id, ordinal", tuple(ids)):
                found[r["hit_id"]].append(_build(HitBasisRecord, basis_fields(r), f"basis of {r['hit_id']}"))
        return {i: tuple(items) for i, items in found.items()}

    def notifications(self, *, incident_id: str | None = None,
                      hit_ids: Sequence[str] | None = None) -> list[IncidentNotificationRecord]:
        if (incident_id is None) == (hit_ids is None):
            raise ValueError("filter notifications by exactly one of incident or hits")
        if incident_id is not None:
            rows = self._db.query("SELECT * FROM incident_notifications WHERE incident_id = ?"
                                  " ORDER BY ordinal", (incident_id,))
        else:
            ids = list(dict.fromkeys(hit_ids or ()))
            if not ids:
                return []
            marks = ",".join("?" * len(ids))
            rows = self._db.query(
                f"SELECT n.* FROM incident_notifications n"
                f" JOIN mission_incidents i ON i.incident_id = n.incident_id"
                f" WHERE n.hit_id IN ({marks}) ORDER BY i.ordinal, n.ordinal", tuple(ids))
        return [_build(IncidentNotificationRecord, notification_fields(r),
                       f"notification {r['notification_id']}") for r in rows]

    def notification(self, notification_id: str) -> IncidentNotificationRecord | None:
        rows = self._db.query("SELECT * FROM incident_notifications WHERE notification_id = ?",
                              (notification_id,))
        if not rows:
            return None
        return _build(IncidentNotificationRecord, notification_fields(rows[0]),
                      f"notification {notification_id}")

    # ------------------------------------------------------------------ review audit
    @staticmethod
    def _audit(r: sqlite3.Row) -> AuditEntry:
        event = _build(AuditEvent, {
            "incident_reference": r["incident_reference"], "action": r["action"], "actor": r["actor"],
            "detail": r["detail"], "from_status": r["from_status"], "to_status": r["to_status"],
            "created_at": datetime.fromisoformat(r["created_at"])}, f"audit row {r['id']}")
        return AuditEntry(audit_id=audit_id_for(int(r["id"])), event=event)

    def audit_entries(self, incident_reference: str) -> list[AuditEntry]:
        rows = self._db.query("SELECT * FROM incident_audit WHERE incident_reference = ? ORDER BY id",
                              (incident_reference,))
        return [self._audit(r) for r in rows]

    def audit_entry(self, audit_id: str) -> AuditEntry | None:
        ref = next((r for r in candidate_refs(audit_id) if r.kind is EvidenceKind.AUDIT), None)
        if ref is None or ref.ordinal is None:
            return None
        rows = self._db.query("SELECT * FROM incident_audit WHERE id = ?", (ref.ordinal,))
        return self._audit(rows[0]) if rows else None

    # ------------------------------------------------------------------ derived timeline
    def _provenance(self, mission_id: str) -> tuple[Provenance, Provenance] | None:
        """(record provenance, analysis provenance) of the mission, or None if it does not exist."""
        rows = self._db.query("SELECT simulated FROM missions WHERE mission_id = ?", (mission_id,))
        if not rows:
            return None
        source = DataSource.SIMULATED if rows[0]["simulated"] else DataSource.RECORDED
        record = Provenance(source=source, producer=INGESTION_PRODUCER)
        header = self.analysis_header(mission_id)
        if header is None:
            return record, record
        return record, Provenance(
            source=source, perception_modality=PerceptionModality(header.perception_modality),
            perception_method=header.reader, producer=ANALYSIS_PRODUCER,
            analysis_version=header.analysis_version, config_fingerprint=header.config_fingerprint,
            evidence_fingerprint=header.evidence_fingerprint)

    def events(self, mission_id: str, query: EventQuery, limit: int = DEFAULT_PAGE_SIZE,
               offset: int = 0) -> Page[EvidenceEvent]:
        check_page(limit, offset)
        provenance = self._provenance(mission_id)
        kinds = [k for k in EventKind if query.kinds is None or k in query.kinds]
        if provenance is None or not kinds:
            return Page((), 0, limit, offset)
        union = " UNION ALL ".join(_EVENT_BRANCHES[k] for k in kinds)
        where, args = [], {"m": mission_id, "sep": SEP}
        if query.time_bounded:
            where.append("occurred_at IS NOT NULL")
        if query.start is not None:
            where.append("occurred_at >= :start")
            args["start"] = query.start.isoformat(timespec="microseconds")
        if query.end is not None:
            where.append("occurred_at < :end")
            args["end"] = query.end.isoformat(timespec="microseconds")
        clause = f"WHERE {' AND '.join(where)}" if where else ""
        timeline = (f"WITH e(kind, occurred_at, recorded_at, rank, seq, subject_id, refs, summary)"
                    f" AS ({union}) SELECT * FROM e {clause}")
        total = int(self._db.scalar(f"SELECT COUNT(*) FROM ({timeline})", args))
        rows = self._db.query(
            f"{timeline} ORDER BY occurred_at IS NULL, COALESCE(occurred_at, recorded_at), rank, seq,"
            " kind || ':' || subject_id LIMIT :limit OFFSET :offset",
            args | {"limit": limit, "offset": offset})
        return Page(tuple(self._event(mission_id, r, provenance) for r in rows), total, limit, offset)

    @staticmethod
    def _event(mission_id: str, r: sqlite3.Row, provenance: tuple[Provenance, Provenance]) -> EvidenceEvent:
        kind = EventKind(r["kind"])
        refs = tuple(dict.fromkeys(x for x in str(r["refs"]).split(SEP) if x))
        record, analysis = provenance
        chosen: Provenance | None
        if kind is EventKind.REVIEW_ACTION:
            chosen = None                                   # a person's action, not derived evidence
        elif kind in _ANALYSIS_KINDS:
            chosen = analysis
        else:
            chosen = record
        recorded = datetime.fromisoformat(r["recorded_at"]) if r["recorded_at"] else None
        return _build(EvidenceEvent, {
            "event_id": f"{kind.value}:{r['subject_id']}", "kind": kind,
            "occurred_at": datetime.fromisoformat(r["occurred_at"]) if r["occurred_at"] else None,
            "recorded_at": recorded, "sequence": int(r["seq"] or 0), "mission_id": mission_id,
            "subject_id": r["subject_id"], "refs": refs, "summary": r["summary"], "provenance": chosen},
            f"event {kind.value}:{r['subject_id']}")

    # ------------------------------------------------------------------ the evidence registry
    def entries(self, query: EvidenceQuery, limit: int = DEFAULT_PAGE_SIZE,
                offset: int = 0) -> Page[EvidenceEntry]:
        """Stored records of every persisted kind matching `query`: one UNION ALL query, filtered,
        counted and paged in SQL. Most recent site-local time first; records with only a system
        time (review actions) last, most recent first; ties cause before effect, then by ID."""
        check_page(limit, offset)
        kinds = [k for k in PERSISTED_KINDS if query.kinds is None or k in query.kinds]
        args: dict[str, Any] = {}
        branches = []
        for kind in kinds:
            column, sql = _ENTRY_BRANCHES[kind]
            branches.append(sql.replace("{MISSION}", f"{column} = :mission" if query.mission_id else "1=1"))
        if query.mission_id:
            args["mission"] = query.mission_id
        where: list[str] = []
        if query.allowed_missions is not None:
            names = []
            for index, mid in enumerate(sorted(query.allowed_missions)):
                name = f"grant_{index}"
                names.append(":" + name)
                args[name] = mid
            where.append("e.mission_id IN (" + ",".join(names) + ")" if names else "0")
        if query.text and query.text.strip():
            where.append("(e.evidence_id LIKE :text ESCAPE '\\' OR e.summary LIKE :text ESCAPE '\\')")
            args["text"] = _like_pattern(query.text.strip())
        if query.location:
            where.append("e.location = :location")
            args["location"] = query.location
        if query.start is not None:
            where.append("e.occurred_at >= :start")
            args["start"] = query.start.isoformat(timespec="microseconds")
        if query.end is not None:
            where.append("e.occurred_at <= :end")
            args["end"] = query.end.isoformat(timespec="microseconds")
        clause = f"WHERE {' AND '.join(where)}" if where else ""
        registry = (
            "WITH e(evidence_id, kind, mission_id, frame_id, incident_id, occurred_at, recorded_at, location,"
            f" level, summary, rank) AS ({' UNION ALL '.join(branches)}) SELECT e.* FROM e {clause}")
        total = int(self._db.scalar(f"SELECT COUNT(*) FROM ({registry})", args))
        rows = self._db.query(
            f"SELECT r.*, ms.simulated, ma.analysis_version, ma.analysed_at AS mission_analysed_at"
            f" FROM ({registry}) r"
            " LEFT JOIN missions ms ON ms.mission_id = r.mission_id"
            " LEFT JOIN mission_analyses ma ON ma.mission_id = r.mission_id"
            " ORDER BY r.occurred_at IS NULL, r.occurred_at DESC, r.rank, r.recorded_at DESC,"
            " length(r.evidence_id), r.evidence_id LIMIT :limit OFFSET :offset",
            args | {"limit": limit, "offset": offset})
        return Page(tuple(self._entry(r) for r in rows), total, limit, offset)

    @staticmethod
    def _entry(r: sqlite3.Row) -> EvidenceEntry:
        def system(value: Any) -> datetime | None:
            return datetime.fromisoformat(value) if value else None

        simulated = r["simulated"]
        return _build(EvidenceEntry, {
            "evidence_id": r["evidence_id"], "kind": r["kind"], "mission_id": r["mission_id"],
            "frame_id": r["frame_id"], "incident_id": r["incident_id"],
            "occurred_at": datetime.fromisoformat(r["occurred_at"]) if r["occurred_at"] else None,
            "recorded_at": system(r["recorded_at"]), "location": r["location"], "level": r["level"],
            "summary": r["summary"],
            "source": (None if simulated is None
                       else DataSource.SIMULATED if simulated else DataSource.RECORDED),
            "analysis_version": r["analysis_version"], "analysed_at": system(r["mission_analysed_at"])},
            f"evidence entry {r['evidence_id']}")
