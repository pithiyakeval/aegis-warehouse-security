"""One SQLite connection shared by the video-intelligence repositories.

The mission, frame, telemetry and correlation repositories share this object, so
they see the same database even when it is ``:memory:``.

- Foreign keys are switched ON (SQLite leaves them off by default).
- The connection runs in autocommit mode; ``write()`` opens an explicit
  ``BEGIN IMMEDIATE`` transaction and rolls back on any error.
- ``sqlite3.OperationalError`` (locked, unreadable) is raised as
  ``DatabaseUnavailableError`` so interfaces can report it without importing sqlite3.
- A re-entrant lock serialises every statement, so one instance can be used from
  Streamlit's worker threads. Other processes are handled by SQLite's file lock
  (``busy_timeout``).
"""
from __future__ import annotations

import sqlite3
import threading
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from aegis.core.exceptions import DatabaseUnavailableError
from aegis.infrastructure.database.sqlite.schema import initialise

_UNAVAILABLE = "The database is unavailable or busy. Try again shortly."

Clock = Callable[[], datetime]


def utc_now() -> datetime:
    return datetime.now(UTC)


class SQLiteDatabase:
    def __init__(self, path: str = ":memory:", clock: Clock = utc_now, busy_timeout_s: float = 5.0,
                 *, read_only: bool = False) -> None:
        self.path = path
        self.clock = clock
        self._lock = threading.RLock()
        target = Path(path).resolve(strict=True).as_uri() + "?mode=ro" if read_only else path
        self._connection = sqlite3.connect(target, check_same_thread=False, timeout=busy_timeout_s,
                                           isolation_level=None, uri=read_only)
        try:
            self._connection.row_factory = sqlite3.Row
            self._connection.execute("PRAGMA foreign_keys = ON")
            if read_only:
                self._connection.execute("PRAGMA query_only=ON")
            else:
                initialise(self._connection)
        except BaseException:              # e.g. a newer schema: do not leak the open connection
            self._connection.close()
            raise

    def now_iso(self) -> str:
        """System record time (UTC) for created_at / updated_at columns."""
        return self.clock().astimezone(UTC).isoformat(timespec="microseconds")

    @contextmanager
    def write(self) -> Iterator[sqlite3.Connection]:
        """One atomic transaction. Everything inside commits together or not at all."""
        with self._lock:
            # A composed operation may call repositories which each own a write.
            # The reentrant lock guarantees only this thread can join its transaction.
            if self._connection.in_transaction:
                self._connection.execute("SAVEPOINT aegis_nested")
                try:
                    yield self._connection
                except BaseException:
                    self._connection.execute("ROLLBACK TO aegis_nested")
                    raise
                finally:
                    self._connection.execute("RELEASE aegis_nested")
                return
            try:
                self._connection.execute("BEGIN IMMEDIATE")
            except sqlite3.OperationalError as exc:       # locked by another process, unreadable file
                raise DatabaseUnavailableError(_UNAVAILABLE) from exc
            try:
                yield self._connection
            except sqlite3.OperationalError as exc:
                self._rollback()
                raise DatabaseUnavailableError(_UNAVAILABLE) from exc
            except BaseException:
                self._rollback()
                raise
            try:
                self._connection.execute("COMMIT")
            except sqlite3.OperationalError as exc:
                self._rollback()
                raise DatabaseUnavailableError(_UNAVAILABLE) from exc

    def _rollback(self) -> None:
        if self._connection.in_transaction:
            self._connection.execute("ROLLBACK")

    def query(self, sql: str, args: Sequence[Any] | Mapping[str, Any] = ()) -> list[sqlite3.Row]:
        with self._lock:
            try:
                return self._connection.execute(sql, args).fetchall()
            except sqlite3.OperationalError as exc:
                raise DatabaseUnavailableError(_UNAVAILABLE) from exc

    def scalar(self, sql: str, args: Sequence[Any] | Mapping[str, Any] = ()) -> Any:
        with self._lock:
            try:
                row = self._connection.execute(sql, args).fetchone()
            except sqlite3.OperationalError as exc:
                raise DatabaseUnavailableError(_UNAVAILABLE) from exc
        return None if row is None else row[0]

    def is_available(self) -> bool:
        """Readiness probe: can the database answer a trivial query right now?"""
        try:
            return bool(self.scalar("SELECT 1") == 1)
        except (DatabaseUnavailableError, sqlite3.ProgrammingError):   # busy, or already closed
            return False

    def close(self) -> None:
        with self._lock:
            self._connection.close()
