"""Private SQLite journal. Never attach this connection to the mission database."""
from __future__ import annotations

import os
import sqlite3
import tempfile
import threading
import time
import uuid
from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager, suppress
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, Self, TypeVar

from aegis.core.config import Settings
from aegis.core.exceptions import (
    ConcurrentUpdateError,
    DatabaseUnavailableError,
    InvestigationNotFoundError,
)

T = TypeVar("T")
APP_ID = 0x4145474A
DEFAULT_RETENTION_SECONDS = 24 * 60 * 60
LEASE_SECONDS = 120
SCHEMA = (
    """CREATE TABLE threads (
      owner TEXT NOT NULL, mission TEXT NOT NULL, cid TEXT NOT NULL, expires REAL NOT NULL,
      PRIMARY KEY(owner, mission, cid), UNIQUE(cid))""",
    """CREATE TABLE runs (
      iid TEXT PRIMARY KEY NOT NULL CHECK(length(iid)=32),
      owner TEXT NOT NULL, mission TEXT NOT NULL, cid TEXT NOT NULL,
      saved REAL NOT NULL, question TEXT NOT NULL,
      status TEXT NOT NULL CHECK(status IN ('COMPLETE','NO_VALID_ANSWER','INTERRUPTED')),
      answer TEXT NOT NULL, turns TEXT NOT NULL, checkpoint TEXT, deadline REAL,
      lease TEXT, lease_until REAL,
      FOREIGN KEY(owner, mission, cid) REFERENCES threads(owner, mission, cid) ON DELETE CASCADE,
      CHECK((checkpoint IS NULL) = (deadline IS NULL)),
      CHECK((lease IS NULL) = (lease_until IS NULL)),
      CHECK(status != 'COMPLETE' OR checkpoint IS NULL))""",
    "CREATE INDEX owned_runs ON runs(owner, mission, saved DESC)",
    "CREATE INDEX thread_runs ON runs(owner, mission, cid)",
    "CREATE INDEX expiry ON threads(expires)",
)
JOB_SCHEMA = """CREATE TABLE IF NOT EXISTS analyst_jobs (
    iid TEXT PRIMARY KEY, owner TEXT NOT NULL, mission TEXT NOT NULL, cid TEXT NOT NULL,
    request_key TEXT NOT NULL, digest TEXT NOT NULL, created REAL NOT NULL, deadline REAL NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('queued','running','recovering','completed',
                                         'failed','cancelled','expired')),
    attempts INTEGER NOT NULL DEFAULT 0, lease TEXT, lease_until REAL, checkpoint TEXT,
    UNIQUE(owner,mission,request_key),
    FOREIGN KEY(owner,mission,cid) REFERENCES threads(owner,mission,cid) ON DELETE CASCADE,
    CHECK((lease IS NULL) = (lease_until IS NULL))
)"""
JOIN = " FROM runs JOIN threads USING(owner,mission,cid) WHERE owner=? AND mission=? "


@dataclass(frozen=True)
class Journal:
    path: Path | None
    evidence: Path | None = None
    clock: Callable[[], float] = time.time
    session: sqlite3.Connection | None = field(default=None, repr=False)
    lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    retention_seconds: int = DEFAULT_RETENTION_SECONDS
    persistent_dir: Path | None = None

    @property
    def session_only(self) -> bool:
        return self.session is not None

    @classmethod
    def configured(cls, settings: Settings) -> Self:
        try:
            seconds = int(os.getenv("AEGIS_HISTORY_RETENTION_SECONDS", str(DEFAULT_RETENTION_SECONDS)))
            if not 1 <= seconds <= 2**31 - 1:
                raise ValueError
            local = settings.is_persistent and not settings.uses_turso
            evidence = Path(settings.database_path).resolve() if local else None
            explicit = os.getenv("AEGIS_HISTORY_PATH")
            directory = os.getenv("AEGIS_HISTORY_PERSISTENT_DIR")
            mode = os.getenv("AEGIS_HISTORY_MODE", "durable" if (
                local or explicit is not None or directory is not None) else "session")
            if mode == "session" and explicit is None and directory is None:
                return cls(None, session=sqlite3.connect(":memory:", check_same_thread=False),
                           retention_seconds=seconds)
            if mode != "durable" or not directory or not Path(directory).is_absolute():
                raise ValueError
            root = Path(directory).resolve(strict=True)
            path = Path(explicit) if explicit is not None else (
                Path(str(evidence) + ".investigations.sqlite3") if evidence else root / "history.sqlite3")
            if not path.is_absolute() or path.parent.resolve(strict=True) != root:
                raise ValueError
            return cls(root / path.name, evidence, retention_seconds=seconds, persistent_dir=root)
        except (OSError, RuntimeError, ValueError, sqlite3.Error):
            return cls(None)

    def _validate_volume(self, path: Path) -> None:
        root = self.persistent_dir
        if root is None:
            return
        marker = root / ".aegis-history"
        if (root.resolve(strict=True) != root or path.parent != root or self.path != path
                or not marker.is_file() or marker.is_symlink() or path == marker
                or not os.access(root, os.R_OK | os.W_OK | os.X_OK)):
            raise ValueError
        for volatile in (Path(tempfile.gettempdir()), Path("/tmp"), Path("/var/tmp"), Path("/run"),
                         Path("/dev/shm")):
            if volatile.is_absolute() and root.is_relative_to(volatile.resolve()):
                raise ValueError
        if os.name == "posix" and root.stat().st_mode & 0o777 != 0o700:
            raise ValueError
        if path.exists() and (not path.is_file() or path.stat().st_nlink != 1
                              or not os.access(path, os.R_OK | os.W_OK)
                              or (os.name == "posix" and path.stat().st_mode & 0o777 != 0o600)):
            raise ValueError

    def readiness(self) -> Literal["durable", "session_only", "unavailable"]:
        """Exercise real journal writes, reads and commit without leaving synthetic history."""
        if not self.session_only and self.persistent_dir is None:
            return "unavailable"
        try:
            with self.transaction() as db:
                key = uuid.uuid4().hex
                db.execute("INSERT INTO threads VALUES (?,?,?,?)", (key, key, key, self.clock() + 1))
                db.execute("""INSERT INTO runs
                    (iid,owner,mission,cid,saved,question,status,answer,turns)
                    VALUES (?,?,?,?,0,'','COMPLETE','{}','{}')""", (key, key, key, key))
                if not db.execute("SELECT 1 FROM runs WHERE iid=?", (key,)).fetchone():
                    raise ValueError
                db.execute("DELETE FROM threads WHERE cid=?", (key,))
                if db.execute("SELECT 1 FROM runs WHERE iid=?", (key,)).fetchone():
                    raise ValueError
        except DatabaseUnavailableError:
            return "unavailable"
        return "session_only" if self.session_only else "durable"

    def cleanup(self) -> None:
        """Run the same expiry sweep used at the start of every journal transaction."""
        with self.transaction():
            pass

    @contextmanager
    def connection(self) -> Iterator[sqlite3.Connection]:
        if self.session is not None:
            with self.lock:
                yield self.session
            return
        if self.path is None:
            raise ValueError("No journal configured")
        path = self.path.resolve()
        self._validate_volume(path)
        for sidecar in ("-journal", "-shm", "-wal"):
            auxiliary = Path(str(path) + sidecar)
            if (auxiliary == self.evidence or auxiliary.is_symlink()
                    or (auxiliary.exists() and auxiliary.stat().st_nlink != 1)):
                raise ValueError("Reserved database path")
        if self.evidence:
            for suffix in ("", "-wal", "-shm", "-journal"):
                protected = Path(str(self.evidence) + suffix)
                same = path.exists() and protected.exists() and path.samefile(protected)
                if path == protected or same:
                    raise ValueError("Reserved database path")
        if not path.exists():
            with suppress(FileExistsError):
                os.close(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
        with closing(sqlite3.connect(path, timeout=3)) as db:
            yield db

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        try:
            with self.connection() as db, db:
                db.row_factory = sqlite3.Row
                db.execute("PRAGMA foreign_keys=ON")
                db.execute("PRAGMA secure_delete=ON")
                db.execute("BEGIN IMMEDIATE")
                app_id = db.execute("PRAGMA application_id").fetchone()[0]
                version = db.execute("PRAGMA user_version").fetchone()[0]
                if app_id == version == 0 and not db.execute("SELECT 1 FROM sqlite_master").fetchone():
                    for statement in SCHEMA:
                        db.execute(statement)
                    db.execute(f"PRAGMA application_id={APP_ID}")
                    db.execute("PRAGMA user_version=1")
                elif (app_id, version) != (APP_ID, 1):
                    raise ValueError("Unexpected database")
                db.execute(JOB_SCHEMA)
                db.execute("""CREATE TABLE IF NOT EXISTS worker_activity(
                    singleton INTEGER PRIMARY KEY CHECK(singleton=1), pulse REAL NOT NULL,
                    recoveries INTEGER NOT NULL DEFAULT 0, failures INTEGER NOT NULL DEFAULT 0)""")
                now = self.clock()
                db.execute("""UPDATE analyst_jobs SET status='expired', checkpoint=NULL,
                    lease=NULL,lease_until=NULL WHERE deadline<=?
                    AND status IN ('queued','running','recovering')""", (now,))
                db.execute("DELETE FROM threads WHERE expires<=?", (now,))
                db.execute("""UPDATE runs SET checkpoint=NULL, deadline=NULL, lease=NULL, lease_until=NULL
                              WHERE deadline<=?""", (now,))
                yield db
        except (OSError, sqlite3.Error, ValueError, TypeError, OverflowError, RuntimeError):
            raise DatabaseUnavailableError("Investigation history unavailable.") from None

    def read_turns(self, owner: str, mission: str, cid: str, supplied: str,
                   decode: Callable[[str], T]) -> T | None:
        with self.transaction() as db:
            row = db.execute("SELECT turns" + JOIN + "AND cid=? AND turns=? LIMIT 1",
                             (owner, mission, cid, supplied)).fetchone()
            return decode(row["turns"]) if row else None

    def save_record(self, owner: str, mid: str, iid: str, cid: str, question: str,
                    status: str, turns: str, encode: Callable[[bool], str], checkpoint: str | None,
                    cutoff: float | None, token: str | None, follow_up: bool, job_token: str | None,
                    capacity: int) -> bool:
        with self.transaction() as db:
            now = self.clock()
            if job_token is not None:
                if token or checkpoint or status != "COMPLETE":
                    raise ValueError("Invalid job completion")
                row = db.execute("""SELECT status FROM analyst_jobs WHERE iid=? AND owner=?
                                  AND mission=? AND cid=?""", (iid, owner, mid, cid)).fetchone()
                if row and row[0] == "completed":
                    return False
                if not db.execute("""UPDATE analyst_jobs SET status='completed',checkpoint=NULL,
                    lease=NULL,lease_until=NULL WHERE iid=? AND owner=? AND mission=? AND cid=?
                    AND lease=? AND lease_until>? AND deadline>? AND status IN ('running','recovering')""",
                                  (iid, owner, mid, cid, job_token, now, now)).rowcount:
                    raise ConcurrentUpdateError("Job no longer owned.")
            elif not follow_up and token is None:
                db.execute("INSERT INTO threads VALUES (?,?,?,?)",
                           (owner, mid, cid, now + self.retention_seconds))
            thread = db.execute("SELECT expires FROM threads WHERE owner=? AND mission=? AND cid=?",
                                (owner, mid, cid)).fetchone()
            if not thread:
                raise InvestigationNotFoundError("Conversation unavailable.")
            deadline = min(thread[0], cutoff) if cutoff is not None else None
            recover = bool(deadline and deadline > now)
            fields = (now, question, status, encode(recover), turns,
                      checkpoint if recover else None, deadline if recover else None)
            if token is None:
                db.execute("""INSERT INTO runs
                    (iid,owner,mission,cid,saved,question,status,answer,turns,checkpoint,deadline)
                    VALUES (?,?,?,?,?,?,?,?,?,?,?)""", (iid, owner, mid, cid, *fields))
            else:
                changed = db.execute("""UPDATE runs SET saved=?,question=?,status=?,answer=?,turns=?,
                    checkpoint=?,deadline=?,lease=NULL,lease_until=NULL
                    WHERE iid=? AND owner=? AND mission=? AND cid=? AND lease=?""",
                                     (*fields, iid, owner, mid, cid, token)).rowcount
                if changed != 1:
                    raise ConcurrentUpdateError("Stale recovery.")
            if self.session_only:
                db.execute("""DELETE FROM runs WHERE owner=? AND iid NOT IN
                              (SELECT iid FROM runs WHERE owner=? ORDER BY saved DESC, rowid DESC LIMIT ?)""",
                           (owner, owner, capacity))
                db.execute("DELETE FROM threads WHERE cid NOT IN (SELECT cid FROM runs)")
        return recover

    def claim_record(self, owner: str, mission: str, iid: str,
                     decode: Callable[[str, str, float], T]) -> tuple[str, T]:
        with self.transaction() as db:
            row = db.execute("SELECT cid,checkpoint,lease_until,deadline" + JOIN + "AND iid=?",
                             (owner, mission, iid)).fetchone()
            now = self.clock()
            if not row or not row["checkpoint"] or row["deadline"] <= now:
                raise InvestigationNotFoundError("Investigation unavailable.")
            if row["lease_until"] and row["lease_until"] > now:
                raise ConcurrentUpdateError("Recovery already in progress.")
            state = decode(row["checkpoint"], row["cid"], now)
            token = uuid.uuid4().hex
            db.execute("UPDATE runs SET lease=?,lease_until=? WHERE iid=? AND owner=? AND mission=?",
                       (token, now + LEASE_SECONDS, iid, owner, mission))
            return token, state

    def release(self, owner: str, mission: str, iid: str, token: str) -> None:
        with self.transaction() as db:
            db.execute("""UPDATE runs SET lease=NULL,lease_until=NULL
                          WHERE iid=? AND owner=? AND mission=? AND lease=?""", (iid, owner, mission, token))

    def read_record(self, owner: str, mission: str, iid: str,
                    decode: Callable[[str, str, str, bool], T]) -> T:
        with self.transaction() as db:
            row = db.execute("SELECT answer,turns,cid,deadline" + JOIN + "AND iid=?",
                             (owner, mission, iid)).fetchone()
            if not row:
                raise InvestigationNotFoundError("Investigation unavailable.")
            return decode(row["answer"], row["turns"], row["cid"], row["deadline"] is not None)

    def recent(self, owner: str, mission: str, offset: int = 0) -> list[dict[str, Any]]:
        with self.transaction() as db:
            rows = db.execute("""SELECT iid AS investigation_id, cid AS conversation_id, question,
                status, saved AS saved_at, expires AS expires_at, deadline AS recover_until""" + JOIN +
                              "ORDER BY saved DESC, iid LIMIT 50 OFFSET ?", (owner, mission, offset))
            return [dict(row) for row in rows]

    def delete(self, owner: str, mission: str, cid: str) -> bool:
        with self.transaction() as db:
            return db.execute("DELETE FROM threads WHERE owner=? AND mission=? AND cid=?",
                              (owner, mission, cid)).rowcount == 1
