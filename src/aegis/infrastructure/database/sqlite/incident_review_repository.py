"""SQLite adapter for ``IncidentReviewRepository``: review status, notes and audit trail.

Rows are re-validated into domain models on read (a corrupt row raises
``DataIntegrityError``). The audit table is append-only, enforced by triggers.
"""
from __future__ import annotations

import sqlite3
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any, TypeVar

from pydantic import BaseModel, ValidationError

from aegis.core.exceptions import ConcurrentUpdateError, DataIntegrityError
from aegis.domain.incidents.review import AuditEvent, IncidentReview, ReviewNote, ReviewStatus
from aegis.infrastructure.database.sqlite.database import SQLiteDatabase

M = TypeVar("M", bound=BaseModel)
MAX_RECENT = 500


def _rebuild(model: type[M], data: dict[str, Any], what: str) -> M:
    try:
        return model.model_validate(data)
    except ValidationError:
        raise DataIntegrityError(f"Stored {what} failed validation.") from None


def _time(raw: str, what: str) -> datetime:
    try:
        return datetime.fromisoformat(raw)
    except ValueError:
        raise DataIntegrityError(f"Stored {what} has an unreadable timestamp.") from None


def _iso(dt: datetime) -> str:
    return dt.astimezone(UTC).isoformat(timespec="microseconds")


class SQLiteIncidentReviewRepository:
    def __init__(self, db: SQLiteDatabase) -> None:
        self._db = db

    def now(self) -> datetime:
        return self._db.clock().astimezone(UTC)

    def get(self, incident_reference: str) -> IncidentReview | None:
        rows = self._db.query("SELECT * FROM incident_reviews WHERE incident_reference = ?",
                              (incident_reference,))
        return self._to_review(rows[0]) if rows else None

    def get_many(self, incident_references: Sequence[str]) -> dict[str, IncidentReview]:
        """The reviews of many incidents, one statement per chunk of 500. Incidents that were
        never reviewed are absent from the result (their status is NEW)."""
        found: dict[str, IncidentReview] = {}
        unique = list(dict.fromkeys(incident_references))
        for start in range(0, len(unique), 500):
            chunk = unique[start:start + 500]
            marks = ",".join("?" * len(chunk))
            for r in self._db.query(f"SELECT * FROM incident_reviews WHERE incident_reference IN ({marks})",
                                    tuple(chunk)):
                found[r["incident_reference"]] = self._to_review(r)
        return found

    def save(self, review: IncidentReview, expected_version: int, audit: AuditEvent) -> IncidentReview:
        now = self.now()
        stored = review.model_copy(update={"version": expected_version + 1, "updated_at": now})
        with self._db.write() as tx:
            if expected_version == 0:
                try:
                    tx.execute("INSERT INTO incident_reviews(incident_reference, status, assignee, version,"
                               " created_at, updated_at) VALUES (?,?,?,?,?,?)",
                               (stored.incident_reference, stored.status.value, stored.assignee,
                                stored.version, _iso(now), _iso(now)))
                except sqlite3.IntegrityError:
                    raise ConcurrentUpdateError(
                        f"Incident {review.incident_reference} was reviewed by someone else first. "
                        "Reload and try again.") from None
            else:
                cur = tx.execute("UPDATE incident_reviews SET status = ?, assignee = ?, version = ?,"
                                 " updated_at = ? WHERE incident_reference = ? AND version = ?",
                                 (stored.status.value, stored.assignee, stored.version, _iso(now),
                                  stored.incident_reference, expected_version))
                if cur.rowcount != 1:
                    raise ConcurrentUpdateError(
                        f"Incident {review.incident_reference} changed since it was loaded. "
                        "Reload and try again.")
            self._insert_audit(tx, audit)
        return stored

    def add_note(self, note: ReviewNote, audit: AuditEvent) -> None:
        with self._db.write() as tx:
            tx.execute("INSERT INTO incident_notes(incident_reference, author, text, created_at)"
                       " VALUES (?,?,?,?)",
                       (note.incident_reference, note.author, note.text, _iso(note.created_at)))
            self._insert_audit(tx, audit)

    def notes(self, incident_reference: str) -> list[ReviewNote]:
        rows = self._db.query("SELECT * FROM incident_notes WHERE incident_reference = ? ORDER BY id",
                              (incident_reference,))
        return [_rebuild(ReviewNote, {"incident_reference": r["incident_reference"], "author": r["author"],
                                      "text": r["text"], "created_at": _time(r["created_at"], "note")},
                         f"note {r['id']}") for r in rows]

    def audit_trail(self, incident_reference: str) -> list[AuditEvent]:
        rows = self._db.query("SELECT * FROM incident_audit WHERE incident_reference = ? ORDER BY id",
                              (incident_reference,))
        return [self._to_audit(r) for r in rows]

    def recent_audit(self, limit: int) -> list[AuditEvent]:
        if not 1 <= limit <= MAX_RECENT:
            raise ValueError(f"limit must be between 1 and {MAX_RECENT}, got {limit}")
        rows = self._db.query("SELECT * FROM incident_audit ORDER BY id DESC LIMIT ?", (limit,))
        return [self._to_audit(r) for r in rows]

    def status_counts(self) -> dict[ReviewStatus, int]:
        rows = self._db.query("SELECT status, COUNT(*) AS n FROM incident_reviews GROUP BY status")
        counts = dict.fromkeys(ReviewStatus, 0)
        for r in rows:
            counts[ReviewStatus(r["status"])] = int(r["n"])
        return counts

    # ------------------------------------------------------------ helpers
    @staticmethod
    def _insert_audit(tx: sqlite3.Connection, a: AuditEvent) -> None:
        tx.execute("INSERT INTO incident_audit(incident_reference, action, actor, detail, from_status,"
                   " to_status, created_at) VALUES (?,?,?,?,?,?,?)",
                   (a.incident_reference, a.action.value, a.actor, a.detail,
                    a.from_status.value if a.from_status else None,
                    a.to_status.value if a.to_status else None, _iso(a.created_at)))

    @staticmethod
    def _to_review(r: sqlite3.Row) -> IncidentReview:
        return _rebuild(IncidentReview, {
            "incident_reference": r["incident_reference"], "status": r["status"], "assignee": r["assignee"],
            "version": r["version"], "updated_at": _time(r["updated_at"], "review")}, "review")

    @staticmethod
    def _to_audit(r: sqlite3.Row) -> AuditEvent:
        return _rebuild(AuditEvent, {
            "incident_reference": r["incident_reference"], "action": r["action"], "actor": r["actor"],
            "detail": r["detail"], "from_status": r["from_status"], "to_status": r["to_status"],
            "created_at": _time(r["created_at"], "audit event")}, f"audit event {r['id']}")
