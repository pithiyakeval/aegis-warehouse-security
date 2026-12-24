"""Transactional background queue on the private investigation journal."""
from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from aegis.core.exceptions import (
    ConcurrentUpdateError,
    DatabaseUnavailableError,
    InvestigationNotFoundError,
)
from aegis.infrastructure.database.sqlite.investigation_journal import LEASE_SECONDS, Journal

MAX_ATTEMPTS = 3
MAX_RUNNING = 2
MAX_PENDING = 32


@dataclass(frozen=True)
class Ticket:
    iid: str
    owner: str
    mission: str
    cid: str
    token: str
    checkpoint: str
    attempts: int
    wait_ms: int
    reclaimed: bool


def _meta(payload: str) -> tuple[bool, float]:
    # Invalid payloads are handled by restore under the job lease, not by the queue scanner.
    try:
        saved = json.loads(payload)
        return saved.get("profile") == "compact-v1", float(saved.get("retry_at") or 0)
    except (ValueError, TypeError, AttributeError, OverflowError, RecursionError):
        return False, 0


class JobStore:
    def __init__(self, journal: Journal) -> None:
        if journal.session_only or journal.persistent_dir is None:
            raise DatabaseUnavailableError("Background execution needs a durable journal.")
        self.db = journal

    def enqueue(self, owner: str, mid: str, iid: str, cid: str, key: str, question: str,
                context: str, checkpoint: str, budget_deadline: float) -> str:
        digest = hashlib.sha256((question + "\0" + context).encode()).hexdigest()
        with self.db.transaction() as db:
            now = self.db.clock()
            old = db.execute("""SELECT iid,digest FROM analyst_jobs
                WHERE owner=? AND mission=? AND request_key=?""", (owner, mid, key)).fetchone()
            if old:
                if old["digest"] != digest:
                    raise ConcurrentUpdateError("Request key already used.")
                return str(old["iid"])
            count = db.execute("""SELECT count(*) FROM analyst_jobs
                WHERE status IN ('queued','running','recovering')""").fetchone()[0]
            if count >= MAX_PENDING:
                raise ConcurrentUpdateError("Background queue full.")
            expiry = now + self.db.retention_seconds
            if context:
                row = db.execute("""SELECT expires FROM threads WHERE owner=? AND mission=? AND cid=?
                    AND EXISTS (SELECT 1 FROM runs WHERE owner=? AND mission=? AND cid=? AND turns=?)""",
                                 (owner, mid, cid, owner, mid, cid, context)).fetchone()
                if not row:
                    raise InvestigationNotFoundError("Conversation unavailable.")
                expiry = row[0]
            else:
                db.execute("INSERT INTO threads VALUES (?,?,?,?)", (owner, mid, cid, expiry))
            deadline = min(expiry, budget_deadline)
            db.execute("""INSERT INTO analyst_jobs
                (iid,owner,mission,cid,request_key,digest,created,deadline,status,checkpoint)
                VALUES (?,?,?,?,?,?,?,?,'queued',?)""",
                       (iid, owner, mid, cid, key, digest, now, deadline, checkpoint))
            return iid

    def outstanding(self, owner: str, mission: str) -> list[dict[str, Any]]:
        with self.db.transaction() as db:
            rows = db.execute("""SELECT iid AS investigation_id, created, status, attempts, lease_until
                FROM analyst_jobs WHERE owner=? AND mission=? AND status!='completed'
                ORDER BY (status IN ('queued','running','recovering')) DESC, created DESC LIMIT 50""",
                              (owner, mission))
            return [self._current(dict(row)) for row in rows]

    def _current(self, result: dict[str, Any]) -> dict[str, Any]:
        if result["lease_until"] and result["lease_until"] <= self.db.clock():
            result["status"] = "recovering" if result["attempts"] < MAX_ATTEMPTS else "failed"
        return result

    def status(self, owner: str, mission: str, iid: str, cancel: bool = False, *,
               preview: Callable[[str, str], dict[str, Any]] | None = None) -> dict[str, Any]:
        with self.db.transaction() as db:
            scope = (owner, mission, iid)
            if cancel:
                db.execute("""UPDATE analyst_jobs SET status='cancelled',lease=NULL,
                    lease_until=NULL,checkpoint=NULL WHERE owner=? AND mission=? AND iid=?
                    AND status IN ('queued','running','recovering')""", scope)
            row = db.execute("""SELECT iid AS investigation_id, status, attempts, deadline,
                expires AS expires_at,lease_until,created,cid,checkpoint
                FROM analyst_jobs JOIN threads USING(owner,mission,cid)
                WHERE owner=? AND mission=? AND iid=?""", scope).fetchone()
            if not row:
                raise InvestigationNotFoundError("Job unavailable.")
            result = self._current(dict(row))
            payload, cid = result.pop("checkpoint"), result.pop("cid")
            if preview and payload and result["status"] in ("queued", "running", "recovering"):
                result["progress"] = preview(payload, cid)
            return result

    def metrics(self) -> dict[str, int | str]:
        """Local operator aggregates. No job, mission, subject or evidence fields."""
        with self.db.transaction() as db:
            now = self.db.clock()
            pulse = db.execute("SELECT * FROM worker_activity").fetchone()
            active, waiting = db.execute("""SELECT count(*) FILTER(WHERE lease_until>?),
                count(*) FILTER(WHERE attempts<? AND (lease_until IS NULL OR lease_until<=?))
                FROM analyst_jobs WHERE status IN ('queued','running','recovering')""",
                                         (now, MAX_ATTEMPTS, now)).fetchone()
            return {"worker": "unobserved" if not pulse else
                    "recent" if 0 <= now - pulse["pulse"] <= 15 else "stale",
                    "active": active, "queue_depth": waiting,
                    "lease_recoveries": pulse["recoveries"] if pulse else 0,
                    "failures": pulse["failures"] if pulse else 0}

    def claim(self) -> Ticket | None:
        with self.db.transaction() as db:
            now = self.db.clock()
            db.execute("""INSERT INTO worker_activity(singleton,pulse) VALUES(1,?)
                ON CONFLICT(singleton) DO UPDATE SET pulse=excluded.pulse""", (now,))
            failed = db.execute("""UPDATE analyst_jobs SET status='failed',lease=NULL,lease_until=NULL
                WHERE attempts>=? AND lease_until<=?""", (MAX_ATTEMPTS, now)).rowcount
            if failed:
                db.execute("UPDATE worker_activity SET failures=failures+?", (failed,))
            if db.execute("SELECT count(*) FROM analyst_jobs WHERE lease_until>?", (now,)
                          ).fetchone()[0] >= MAX_RUNNING:
                return None
            # A cooldown lives in the fenced checkpoint, never in an active worker slot.
            # A single compact provider is configured per deployment. Standard jobs remain eligible.
            waiting = db.execute("""SELECT checkpoint FROM analyst_jobs
                WHERE status='recovering' AND lease IS NULL AND checkpoint IS NOT NULL""")
            cooling = False
            for item in waiting:
                compact, until = _meta(item["checkpoint"])
                if compact and until > now:
                    cooling = True
                    break
            candidates = db.execute("""SELECT * FROM analyst_jobs j
                WHERE status IN ('queued','running','recovering') AND deadline>?
                  AND (lease_until IS NULL OR lease_until<=?) AND attempts<?
                  AND NOT EXISTS (SELECT 1 FROM analyst_jobs a WHERE a.owner=j.owner AND a.lease_until>?)
                ORDER BY created,iid""", (now, now, MAX_ATTEMPTS, now))
            row = next((r for r in candidates if not cooling or
                        not _meta(r["checkpoint"])[0]), None)
            if not row:
                return None
            token = uuid.uuid4().hex
            db.execute("""UPDATE analyst_jobs SET attempts=attempts+1,lease=?,lease_until=min(?,deadline),
                       status=CASE WHEN attempts=0 THEN 'running' ELSE 'recovering' END WHERE iid=?""",
                       (token, now + LEASE_SECONDS, row["iid"]))
            reclaimed = row["lease_until"] is not None
            if reclaimed:
                db.execute("UPDATE worker_activity SET recoveries=recoveries+1")
            return Ticket(row["iid"], row["owner"], row["mission"], row["cid"], token,
                          row["checkpoint"], row["attempts"] + 1,
                          int((now - row["created"]) * 1000), reclaimed)

    def update(self, ticket: Ticket, snapshot: str | None = None, *, retry: bool = False,
               delay: float = 0) -> None:
        """Checkpoint and renew, or surrender a fenced claim on error."""
        with self.db.transaction() as db:
            now = self.db.clock()
            values: tuple[Any, ...]
            if snapshot is not None:
                values = (snapshot, now + LEASE_SECONDS)
                operation = "checkpoint=?,lease_until=min(?,deadline)"
            else:
                values = ("recovering" if retry and ticket.attempts < MAX_ATTEMPTS else "failed",)
                operation = "status=?,lease=NULL,lease_until=NULL"
                if delay > 0 and values[0] == "recovering":
                    current = db.execute("""SELECT checkpoint,deadline FROM analyst_jobs
                        WHERE iid=? AND owner=? AND mission=? AND lease=?""",
                        (ticket.iid, ticket.owner, ticket.mission, ticket.token)).fetchone()
                    if not current:
                        raise ConcurrentUpdateError("Job no longer owned.")
                    saved = json.loads(current["checkpoint"])
                    saved["retry_at"] = min(current["deadline"], now + delay)
                    operation += ",checkpoint=?"
                    values += (json.dumps(saved),)
            if not db.execute("UPDATE analyst_jobs SET " + operation + """
                    WHERE iid=? AND owner=? AND mission=? AND lease=? AND lease_until>? AND deadline>?""",
                              (*values, ticket.iid, ticket.owner, ticket.mission, ticket.token, now, now)
                              ).rowcount:
                raise ConcurrentUpdateError("Job no longer owned.")
            db.execute("UPDATE worker_activity SET pulse=?, failures=failures+?",
                       (now, int(snapshot is None and values[0] == "failed")))
