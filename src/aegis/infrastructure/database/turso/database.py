"""Turso adapter: the ``SQLiteDatabase`` contract over Turso Cloud (SQL over HTTP).

The repositories are written for ``SQLiteDatabase``. This class offers the same
surface (``write()``, ``query()``, ``scalar()``, ``now_iso()``, ``is_available()``,
``close()``) through the ``turso-serverless`` driver (verified against 0.1.0):

- Rows support access by column name and by index (the driver's ``Row``).
- Parameters are always bound by the server (``?`` placeholders); SQL is never
  built from values.
- Driver errors become the ``sqlite3`` error types the repositories already catch
  (``IntegrityError`` for constraint failures, ``OperationalError`` otherwise), and
  ``write()``/``query()``/``scalar()`` report ``OperationalError`` as
  ``DatabaseUnavailableError``, exactly like ``SQLiteDatabase``.

Remote behaviour this adapter has to handle (Turso docs and the driver source):

- Every HTTP stream is a separate server connection, and Turso expires streams
  after about 10 seconds idle. ``PRAGMA foreign_keys`` is per connection, so it is
  switched on and then VERIFIED inside every write transaction, never assumed.
- An expired stream fails the next request once; the driver then starts a new
  stream. Reads and the start of a write are retried ONCE for that reason. A
  statement inside a transaction is never retried, and a statement never runs if
  its transaction has been lost (it would otherwise auto-commit on a new stream).
- The driver sets no HTTP timeout; ``HTTP_TIMEOUT_S`` bounds every request so a
  stalled network cannot hang the dashboard.
- ``PRAGMA user_version`` is read-only on Turso Cloud, so the schema version is
  kept in the ``_aegis_metadata`` table and ``PRAGMA user_version`` reads are
  answered from it.

Schema (see ``_open_schema``): a database at the latest version is checked for every
expected table, index and trigger. An EMPTY database is provisioned with exactly the
schema the SQLite migrations create, in ONE atomic request (nothing to back up, and
no partial schema is possible). A non-empty database without a version, or one at an
older version, is REFUSED: the verified file backup that protects SQLite upgrades
cannot be made here, so a remote upgrade needs a separately planned migration.
"""
from __future__ import annotations

import importlib
import logging
import sqlite3
import threading
import types
import urllib.error
import urllib.request
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, TypeVar
from urllib.parse import urlsplit

from aegis.core.exceptions import DatabaseSchemaError, DatabaseUnavailableError
from aegis.infrastructure.database.sqlite.schema import LATEST_VERSION, initialise

log = logging.getLogger(__name__)

_UNAVAILABLE = "The database is unavailable or busy. Try again shortly."
_COMMIT_UNKNOWN = ("The database did not confirm the save, so it may or may not have been stored. "
                   "Reload to check before trying again.")

HTTP_TIMEOUT_S = 30.0                    # per HTTP request to Turso
_BATCH_STEPS = 500                       # executemany rows per HTTP request
METADATA_TABLE = "_aegis_metadata"
_METADATA_DDL = (f"CREATE TABLE IF NOT EXISTS {METADATA_TABLE} ("
                 "id INTEGER PRIMARY KEY CHECK (id = 1), schema_version INTEGER NOT NULL)")

Params = Sequence[Any] | Mapping[str, Any]
Clock = Callable[[], datetime]
T = TypeVar("T")


def utc_now() -> datetime:
    return datetime.now(UTC)


# ---------------------------------------------------------------- driver loading
def _load_driver() -> Any:
    try:
        driver = importlib.import_module("turso_serverless")
    except ImportError as exc:
        raise DatabaseUnavailableError(
            "Turso storage needs the 'turso-serverless' package. Install the project dependencies.") from exc
    _bound_request_time(importlib.import_module("turso_serverless.session"))
    return driver


class _UrllibWithTimeout:
    """Stands in for the ``urllib`` package inside ``turso_serverless.session`` ONLY.

    The driver calls ``urllib.request.urlopen(req)`` without a timeout, so a stalled
    connection would block forever. This object passes ``Request`` and the error
    classes through unchanged and adds ``timeout`` to ``urlopen``. A timeout raises
    ``OSError``, which the driver already reports as a failed request.
    """

    def __init__(self, timeout_s: float) -> None:
        self.error = urllib.error
        self.request = types.SimpleNamespace(Request=urllib.request.Request, urlopen=self._urlopen)
        self.timeout_s = timeout_s

    def _urlopen(self, request: Any, *args: Any, **kwargs: Any) -> Any:
        kwargs.setdefault("timeout", self.timeout_s)
        return urllib.request.urlopen(request, *args, **kwargs)


_PATCH_LOCK = threading.Lock()


def _bound_request_time(session_module: Any) -> None:
    with _PATCH_LOCK:
        current = getattr(session_module, "urllib", None)
        if isinstance(current, _UrllibWithTimeout):
            return
        if current is not urllib:
            # A different driver layout: leave it alone, but say so (requests are unbounded).
            log.warning("turso request timeout not installed: unexpected driver layout")
            return
        session_module.urllib = _UrllibWithTimeout(HTTP_TIMEOUT_S)


def _translate(exc: BaseException, driver: Any) -> BaseException:
    """Driver (DB-API) error -> the sqlite3 error type the repositories catch."""
    for source, target in ((driver.IntegrityError, sqlite3.IntegrityError),
                           (driver.ProgrammingError, sqlite3.ProgrammingError),
                           (driver.InterfaceError, sqlite3.InterfaceError),
                           (driver.DataError, sqlite3.DataError),
                           (driver.NotSupportedError, sqlite3.NotSupportedError),
                           (driver.InternalError, sqlite3.InternalError),
                           (driver.OperationalError, sqlite3.OperationalError),
                           (driver.DatabaseError, sqlite3.DatabaseError),
                           (driver.Error, sqlite3.Error)):
        if isinstance(exc, source):
            return target(str(exc))
    return exc


def _classify(message: str, code: str | None) -> sqlite3.Error:
    """A server error as the driver classifies it: a SQLITE_CONSTRAINT* code (or, without a
    code, a constraint message) is an integrity error; anything else is operational."""
    if code:
        constraint = code.startswith("SQLITE_CONSTRAINT")
    else:
        lower = message.lower()
        constraint = "constraint" in lower or "unique" in lower or "primary key" in lower
    return sqlite3.IntegrityError(message) if constraint else sqlite3.OperationalError(message)


def _raise_step_error(error: Any) -> None:
    if error:
        raise _classify(str(error.get("message") or "statement failed"), error.get("code"))


class _Rows:
    """A cursor over rows computed by the adapter (the emulated PRAGMA user_version, executemany)."""

    lastrowid = None
    description = None

    def __init__(self, rows: list[tuple[Any, ...]], rowcount: int = -1) -> None:
        self._rows = iter(rows)
        self.rowcount = rowcount

    def fetchone(self) -> Any:
        return next(self._rows, None)

    def fetchall(self) -> list[Any]:
        return list(self._rows)

    def __iter__(self) -> Iterator[Any]:
        return self._rows


def _normalised(sql: str) -> str:
    return " ".join(sql.strip().rstrip(";").split()).casefold()


class _Connection:
    """The ``tx`` object repositories receive from ``write()`` (and the adapter's own handle).

    While ``in_write`` is set, a statement is refused if the transaction is no longer
    open: after a lost stream it would otherwise run, and commit, on its own.

    ``executemany`` and the start of a write use the protocol's pipeline request (one HTTP
    request each, on the same stream) when the driver exposes it, because Turso gives an
    open transaction only a few seconds and every statement is otherwise its own request.
    """

    def __init__(self, native: Any, driver: Any) -> None:
        self._native = native
        self._driver = driver
        self.in_write = False
        self.closed = False
        self._pipeline: Callable[[list[dict[str, Any]]], list[dict[str, Any]]] | None = getattr(
            getattr(native, "_session", None), "execute_pipeline", None)
        self._protocol = importlib.import_module("turso_serverless.protocol") if self._pipeline else None

    def _check_transaction(self) -> None:
        if self.closed:          # the pipeline path bypasses the driver's own closed check
            raise sqlite3.ProgrammingError("Cannot operate on a closed database.")
        if self.in_write and not self._native.in_transaction:
            raise sqlite3.OperationalError("the database transaction was lost; nothing more is sent")

    def _send(self, requests: list[dict[str, Any]]) -> list[dict[str, Any]]:
        assert self._pipeline is not None
        self._check_transaction()
        try:
            results = self._pipeline(requests)
        except RuntimeError as exc:        # transport failure (the stream is reset) or a server refusal
            raise _classify(str(exc), getattr(exc, "code", None)) from exc
        for result in results:
            if result.get("type") == "error":
                _raise_step_error(result.get("error") or {"message": "request failed"})
        return results

    def _step(self, sql: str, args: Params, previous: int | None) -> dict[str, Any]:
        assert self._protocol is not None
        condition = None if previous is None else {"type": "ok", "step": previous}
        if isinstance(args, Mapping):
            named = [(k if k[:1] in ":@$" else f":{k}", v) for k, v in args.items()]
            return dict(self._protocol.build_batch_step(sql, named_args=named, want_rows=False,
                                                        condition=condition))
        return dict(self._protocol.build_batch_step(sql, args=list(args), want_rows=False,
                                                    condition=condition))

    @property
    def in_transaction(self) -> bool:
        return bool(self._native.in_transaction)

    def _call(self, fn: Callable[..., T], *args: Any) -> T:
        self._check_transaction()
        try:
            return fn(*args)
        except self._driver.Error as exc:
            raise _translate(exc, self._driver) from exc

    def execute(self, sql: str, args: Params = ()) -> Any:
        if _normalised(sql) == "pragma user_version":
            row = self._call(self._native.execute,
                             f"SELECT schema_version FROM {METADATA_TABLE} WHERE id = 1").fetchone()
            return _Rows([(0 if row is None else int(row[0]),)])
        return self._call(self._native.execute, sql, args)

    def executemany(self, sql: str, seq_of_args: Iterable[Params]) -> Any:
        """Like sqlite3: rows in order, stopping at the first failure (each step runs only if the
        previous one succeeded), with the first error raised."""
        if self._pipeline is None:
            return self._call(self._native.executemany, sql, seq_of_args)
        rows, total = list(seq_of_args), 0
        for start in range(0, len(rows), _BATCH_STEPS):
            chunk = rows[start:start + _BATCH_STEPS]
            steps = [self._step(sql, args, None if i == 0 else i - 1) for i, args in enumerate(chunk)]
            batch = self._send([{"type": "batch", "batch": {"steps": steps}}])[0]["response"]["result"]
            for error in batch.get("step_errors") or ():
                _raise_step_error(error)
            done = batch.get("step_results") or ()
            total += sum(int((r or {}).get("affected_row_count") or 0) for r in done)
        return _Rows([], rowcount=total)

    def begin_with_foreign_keys(self) -> bool:
        """Foreign keys ON, then BEGIN IMMEDIATE, then read the setting INSIDE the transaction:
        one request on one stream. True if foreign keys are enforced in the open transaction."""
        if self._pipeline is None or self._protocol is None:
            self.executescript("PRAGMA foreign_keys = ON; BEGIN IMMEDIATE;")
            return bool(self.in_transaction and self.execute("PRAGMA foreign_keys").fetchone()[0] == 1)
        results = self._send([{"type": "sequence", "sql": "PRAGMA foreign_keys = ON; BEGIN IMMEDIATE;"},
                              {"type": "execute", "stmt": {"sql": "PRAGMA foreign_keys", "want_rows": True}}])
        rows = results[1]["response"]["result"]["rows"]
        return bool(self.in_transaction and rows and self._protocol.decode_value(rows[0][0]) == 1)

    def executescript(self, script: str) -> Any:
        return self._call(self._native.executescript, script)

    def rollback_if_open(self) -> None:
        """Best effort: the server also rolls back when the stream closes or expires."""
        try:
            if self._native.in_transaction:
                self._native.execute("ROLLBACK")
        except self._driver.Error:
            log.warning("turso rollback failed; the server discards the transaction with its stream")

    def close(self) -> None:
        self.closed = True
        self._native.close()


# ---------------------------------------------------------------- expected schema
def expected_schema() -> list[tuple[str, str, str]]:
    """(type, name, sql) of every table, index and trigger the SQLite migrations create on an
    empty database, in creation order. Taken from a scratch in-memory SQLite database, so the
    Turso schema is the migrated schema, statement for statement."""
    scratch = sqlite3.connect(":memory:", isolation_level=None)
    try:
        scratch.execute("PRAGMA foreign_keys = ON")
        initialise(scratch)                    # in memory: nothing to back up
        rows = scratch.execute(
            "SELECT type, name, sql FROM sqlite_master "
            "WHERE sql IS NOT NULL AND name NOT LIKE 'sqlite_%' ORDER BY rowid").fetchall()
    finally:
        scratch.close()
    return [(str(t), str(n), str(s)) for t, n, s in rows]


def _normalised_definition(sql: str) -> str:
    """Whitespace-insensitive SQL text (case is kept: CHECK lists hold case-sensitive literals)."""
    text = " ".join(sql.split())
    for mark in "(),":
        text = text.replace(f" {mark}", mark).replace(f"{mark} ", mark)
    return text


@dataclass(frozen=True)
class SchemaDifferences:
    """How a database's tables, indexes and triggers differ from the migrated SQLite schema."""

    missing: tuple[str, ...] = ()       # expected, absent
    different: tuple[str, ...] = ()     # present, but defined differently
    extra: tuple[str, ...] = ()         # present, not created by AEGIS (reported, never touched)

    @property
    def compatible(self) -> bool:
        return not self.missing and not self.different


def schema_differences(expected: Iterable[tuple[str, str, str]],
                       found: Iterable[tuple[Any, Any, Any]]) -> SchemaDifferences:
    """Compare ``expected_schema()`` with ``(type, name, sql)`` rows read from ``sqlite_master``.

    Internal objects (``sqlite_*``, the AEGIS metadata table, automatic indexes without SQL) are
    ignored. Objects are named ``"<type> <name>"``.
    """
    wanted = {(t, n): _normalised_definition(s) for t, n, s in expected}
    present = {(str(t), str(n)): _normalised_definition(str(s)) for t, n, s in found
               if s is not None and not str(n).startswith("sqlite_") and str(n) != METADATA_TABLE}
    return SchemaDifferences(
        missing=tuple(sorted(f"{t} {n}" for (t, n) in wanted.keys() - present.keys())),
        different=tuple(sorted(f"{key[0]} {key[1]}" for key, sql in wanted.items()
                               if key in present and present[key] != sql)),
        extra=tuple(sorted(f"{t} {n}" for (t, n) in present.keys() - wanted.keys())))


def provisioning_script(schema: list[tuple[str, str, str]]) -> str:
    """One transaction: claim the version row first (fails if any version is recorded),
    then create every object (fails if any already exists, none use IF NOT EXISTS)."""
    statements = ["BEGIN IMMEDIATE", _METADATA_DDL,
                  f"INSERT INTO {METADATA_TABLE} (id, schema_version) VALUES (1, {int(LATEST_VERSION)})",
                  *(sql for _type, _name, sql in schema), "COMMIT"]
    return ";\n".join(statements) + ";"


# ---------------------------------------------------------------- the adapter
class TursoDatabase:
    """One Turso connection shared by a set of AEGIS repositories (thread-safe, one stream)."""

    def __init__(self, url: str, auth_token: str, clock: Clock = utc_now) -> None:
        if not url or not auth_token:
            raise ValueError("A Turso database URL and auth token are required")
        self._driver = _load_driver()
        self._host = urlsplit(url).hostname or "turso"
        self.clock = clock
        self._lock = threading.RLock()
        native = self._driver.connect(url, auth_token=auth_token, isolation_level=None)
        # Rows by name and index; the driver returns plain tuples without a row factory.
        native.row_factory = lambda _cursor, row: row
        self._connection = _Connection(native, self._driver)
        try:
            with self._lock:
                self._retry_once(self._open_schema)
        except sqlite3.OperationalError as exc:
            self._connection.close()
            log.error("turso database could not be opened", extra={"error_type": type(exc).__name__,
                                                                   "reason": str(exc)})
            raise DatabaseUnavailableError(_UNAVAILABLE) from exc
        except BaseException:
            self._connection.close()
            raise

    @property
    def path(self) -> str:
        """Where the data lives, for labels and logs (no credentials)."""
        return f"turso://{self._host}"

    def now_iso(self) -> str:
        """System record time (UTC) for created_at / updated_at columns."""
        return self.clock().astimezone(UTC).isoformat(timespec="microseconds")

    # ---------------------------------------------------------- schema
    def _open_schema(self) -> None:
        c = self._connection
        has_metadata = c.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
                                 (METADATA_TABLE,)).fetchone() is not None
        version = int(c.execute("PRAGMA user_version").fetchone()[0]) if has_metadata else 0
        if version > LATEST_VERSION:
            raise DatabaseSchemaError(
                f"The Turso database is at schema version {version}, but this AEGIS version only knows up "
                f"to {LATEST_VERSION}. Upgrade AEGIS; the database was not modified.")
        schema = expected_schema()
        if version == 0:
            self._provision_empty(schema)
        elif version < LATEST_VERSION:
            raise DatabaseSchemaError(
                f"The Turso database is at schema version {version}; this AEGIS version needs "
                f"{LATEST_VERSION}. Remote databases are not upgraded automatically, because the verified "
                "backup that protects SQLite upgrades cannot be made here. Back up (or branch) the "
                "database and plan the migration first; the database was not modified.")
        self._verify_schema(schema)
        self._verify_foreign_keys()

    def _provision_empty(self, schema: list[tuple[str, str, str]]) -> None:
        c = self._connection
        existing = [str(r[0]) for r in c.execute(
            "SELECT name FROM sqlite_master WHERE name NOT LIKE 'sqlite_%' AND name != ? ORDER BY name",
            (METADATA_TABLE,)).fetchall()]
        if existing:
            shown = ", ".join(existing[:5]) + (" …" if len(existing) > 5 else "")
            raise DatabaseSchemaError(
                "The Turso database is not empty but has no AEGIS schema version "
                f"(found: {shown}). Refusing to modify an unrecognised database.")
        log.info("provisioning empty turso database", extra={"schema_version": LATEST_VERSION})
        try:
            c.executescript(provisioning_script(schema))
        except BaseException:
            c.rollback_if_open()
            raise

    def _verify_schema(self, schema: list[tuple[str, str, str]]) -> None:
        """Every expected object must exist (else refused). A definition that differs from the
        migrated SQLite text is reported, not refused: the server may store equivalent SQL with
        different formatting, and ``scripts/check_turso.py`` reports it for a person to review."""
        diff = schema_differences(schema, self._connection.execute(
            "SELECT type, name, sql FROM sqlite_master").fetchall())
        if diff.missing:
            raise DatabaseSchemaError(
                f"The Turso database records schema version {LATEST_VERSION} but lacks "
                f"{len(diff.missing)} expected object(s) (first: {diff.missing[0]}). It was not modified.")
        if diff.different:
            log.warning("turso schema definitions differ from the migrated SQLite schema; run "
                        "scripts/check_turso.py", extra={"objects": list(diff.different)})

    def _verify_foreign_keys(self) -> None:
        c = self._connection
        c.execute("PRAGMA foreign_keys = ON")
        if c.execute("PRAGMA foreign_keys").fetchone()[0] != 1:
            raise DatabaseSchemaError("Turso did not enable foreign-key enforcement; refusing to use it.")

    # ---------------------------------------------------------- transactions
    def _retry_once(self, operation: Callable[[], T]) -> T:
        """Run, and once more if it failed as unavailable (an expired stream fails one request)."""
        try:
            return operation()
        except sqlite3.OperationalError:
            if self._connection.in_write or self._connection.in_transaction:
                raise
            log.info("turso request failed; retrying once on a new stream")
            return operation()

    def _begin(self) -> None:
        c = self._connection
        c.rollback_if_open()        # never let a leftover transaction be committed by the next one
        if not c.begin_with_foreign_keys():
            c.rollback_if_open()
            raise DatabaseSchemaError("Foreign-key enforcement is not active on the Turso connection; "
                                      "nothing was written.")

    @contextmanager
    def write(self) -> Iterator[_Connection]:
        """One atomic transaction. Everything inside commits together or not at all."""
        c = self._connection
        with self._lock:
            try:
                self._retry_once(self._begin)
            except sqlite3.OperationalError as exc:
                raise DatabaseUnavailableError(_UNAVAILABLE) from exc
            c.in_write = True
            try:
                try:
                    yield c
                except sqlite3.OperationalError as exc:
                    c.rollback_if_open()
                    raise DatabaseUnavailableError(_UNAVAILABLE) from exc
                except BaseException:
                    c.rollback_if_open()
                    raise
                try:
                    c.execute("COMMIT")
                except sqlite3.OperationalError as exc:
                    if c.in_transaction:          # refused by the server: nothing was committed
                        c.rollback_if_open()
                        raise DatabaseUnavailableError(_UNAVAILABLE) from exc
                    log.warning("turso commit outcome unknown")
                    raise DatabaseUnavailableError(_COMMIT_UNKNOWN) from exc
                except BaseException:
                    c.rollback_if_open()
                    raise
            finally:
                c.in_write = False

    # ---------------------------------------------------------- reads
    def query(self, sql: str, args: Params = ()) -> list[Any]:
        with self._lock:
            try:
                return self._retry_once(lambda: list(self._connection.execute(sql, args).fetchall()))
            except sqlite3.OperationalError as exc:
                raise DatabaseUnavailableError(_UNAVAILABLE) from exc

    def scalar(self, sql: str, args: Params = ()) -> Any:
        with self._lock:
            try:
                row = self._retry_once(lambda: self._connection.execute(sql, args).fetchone())
            except sqlite3.OperationalError as exc:
                raise DatabaseUnavailableError(_UNAVAILABLE) from exc
        return None if row is None else row[0]

    def is_available(self) -> bool:
        """Readiness probe: can the database answer a trivial query right now?"""
        try:
            return bool(self.scalar("SELECT 1") == 1)
        except (DatabaseUnavailableError, sqlite3.ProgrammingError):   # unreachable, or already closed
            return False

    def close(self) -> None:
        with self._lock:
            self._connection.close()
