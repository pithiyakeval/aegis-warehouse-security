"""A local stand-in for Turso Cloud, at the driver's HTTP session layer.

Only ``turso_serverless.connection.Session`` is replaced; the real driver's Connection,
Cursor, Row and error classification run unchanged. The fake server behaves like Turso
where AEGIS depends on it:

- each stream is its own SQLite connection to one shared database file, so
  ``PRAGMA foreign_keys`` starts OFF on every new stream (SQLite's default);
- a stream can expire: the next request fails with a transport error (``ProtocolError``,
  as for HTTP 404), the stream's open transaction is rolled back and the driver starts
  a new stream;
- ``PRAGMA user_version = N`` is refused (it is read-only on Turso Cloud);
- pipeline ``execute``, ``batch`` (with ``ok`` step conditions) and ``sequence`` requests
  are answered in the protocol's JSON shapes (PROTOCOL.md sections 6.1-6.3);
- errors carry SQLite result codes, so constraint failures classify as IntegrityError;
- with ``read_only_token`` set, only reads are accepted (SELECT/WITH/EXPLAIN and PRAGMA
  reads); everything else, including ``PRAGMA foreign_keys = ON`` and BEGIN, is refused,
  as Turso refuses it for a read-only token;
- ``fail_when(sql, args)`` loses a request before its statement runs, and
  ``lose_response_when(sql, args)`` after it ran (a COMMIT is then stored, but the client
  never hears so); either way the stream dies with ``transport_error`` as the message;
- ``echo_values_in_errors`` makes error messages repeat the statement's parameters (the
  real server does not; it proves the adapter's diagnostics remove them anyway).
"""
from __future__ import annotations

import sqlite3
import urllib
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import pytest

try:                     # only the Turso tests need the driver; the SQLite tests here do not
    import turso_serverless.connection as driver_connection
    import turso_serverless.session as driver_session
    from turso_serverless.protocol import ProtocolError, ServerError, decode_value, encode_value
    from turso_serverless.session import StmtResult
except ImportError:      # pragma: no cover - the driver is a declared dependency
    driver_connection = None

URL = "libsql://aegis-test.example.turso.io"
TOKEN = "test-token-not-a-secret"


def _server_error(exc: sqlite3.Error, echoed: Any = None) -> ServerError:
    code = "SQLITE_CONSTRAINT" if isinstance(exc, sqlite3.IntegrityError) else "SQLITE_ERROR"
    return ServerError(str(exc) if echoed is None else f"{exc} (values: {echoed!r})", code=code)


def _statements(script: str) -> list[str]:
    out, buffer = [], ""
    for chunk in script.split(";"):
        buffer += chunk + ";"
        if sqlite3.complete_statement(buffer):
            if buffer.strip(" \n;"):
                out.append(buffer.strip())
            buffer = ""
    return out


def _is_read(normalised_sql: str) -> bool:
    keyword = normalised_sql.split(" ", 1)[0].split("(", 1)[0]
    if keyword == "pragma":
        return "=" not in normalised_sql and "(" not in normalised_sql
    return keyword in ("select", "with", "explain")


@dataclass
class FakeTurso:
    path: str
    url: str = URL
    token: str = TOKEN
    requests: list[tuple[str, str, tuple[Any, ...]]] = field(default_factory=list)   # (kind, sql, args)
    sessions: list[FakeSession] = field(default_factory=list)
    fail_next: list[str] = field(default_factory=list)       # SQL prefixes: next request fails in transport
    refuse_sql: list[str] = field(default_factory=list)      # SQL substrings the server rejects
    ignore_foreign_keys_pragma: bool = False                 # a server that silently ignores it
    read_only_token: bool = False                            # the token only allows reads
    transport_error: str = "request failed: timed out"       # message of every lost request
    fail_when: Callable[[str, tuple[Any, ...]], bool] | None = None           # lost before it runs
    lose_response_when: Callable[[str, tuple[Any, ...]], bool] | None = None  # lost after it ran
    echo_values_in_errors: bool = False

    def expire_streams(self) -> None:
        """Every open stream expires (as after ~10 s idle on Turso)."""
        for session in self.sessions:
            session.expired = True

    def count(self, kind: str) -> int:
        return sum(1 for k, _sql, _args in self.requests if k == kind)

    def sent(self, value: Any) -> bool:
        """Was `value` ever sent as a statement parameter?"""
        return any(value in args for _kind, _sql, args in self.requests)

    def raw(self) -> sqlite3.Connection:
        """A separate connection for assertions (not through the adapter)."""
        return sqlite3.connect(self.path, isolation_level=None)


class FakeSession:
    def __init__(self, server: FakeTurso, url: str, auth_token: str | None = None) -> None:
        assert url == URL and auth_token == TOKEN
        self.server = server
        self.conn: sqlite3.Connection | None = None
        self.expired = False
        server.sessions.append(self)

    # -- stream lifecycle
    def _stream(self) -> sqlite3.Connection:
        if self.expired and self.conn is not None:
            self.conn.close()                       # the server rolls the transaction back
            self.conn = None
            self.expired = False
            raise ProtocolError("HTTP status 404: stream expired")
        self.expired = False
        if self.conn is None:
            self.conn = sqlite3.connect(self.server.path, isolation_level=None, timeout=0.2,
                                        check_same_thread=False)
        return self.conn

    def _transport(self, sql: str) -> None:
        for prefix in list(self.server.fail_next):
            if sql.lstrip().upper().startswith(prefix):
                self.server.fail_next.remove(prefix)
                self._drop_stream()
                raise ProtocolError(self.server.transport_error)

    def _drop_stream(self) -> None:
        """The stream dies: the server rolls back whatever transaction it had open."""
        if self.conn is not None:
            self.conn.close()
            self.conn = None

    @property
    def autocommit(self) -> bool:
        return self.conn is None or not self.conn.in_transaction

    def _run(self, conn: sqlite3.Connection, sql: str, args: list[Any] | None,
             named: list[tuple[str, Any]] | None) -> sqlite3.Cursor:
        normalised = " ".join(sql.split()).casefold()
        if self.server.read_only_token and not _is_read(normalised):
            raise ServerError("Authorization forbidden: the token is read-only", code="SQLITE_AUTH")
        if normalised.startswith("pragma user_version") and "=" in normalised:
            raise ServerError("PRAGMA user_version is read-only", code="SQLITE_AUTH")
        if self.server.ignore_foreign_keys_pragma and normalised.startswith("pragma foreign_keys ="):
            sql = "SELECT 1"
        for refused in self.server.refuse_sql:
            if refused in sql:
                raise ServerError(f"unsupported statement: {refused}", code="SQLITE_ERROR")
        params: Any = dict((k.lstrip(":@$"), v) for k, v in named) if named else (args or [])
        values = tuple(args or ()) + tuple(v for _k, v in named or ())
        if self.server.fail_when is not None and self.server.fail_when(sql, values):
            self._drop_stream()
            raise ProtocolError(self.server.transport_error)
        try:
            cursor = conn.execute(sql, params)
        except sqlite3.Error as exc:
            raise _server_error(exc, params if self.server.echo_values_in_errors else None) from None
        if self.server.lose_response_when is not None and self.server.lose_response_when(sql, values):
            self._drop_stream()                     # it ran (a COMMIT is stored); the answer is lost
            raise ProtocolError(self.server.transport_error)
        return cursor

    # -- the two endpoints the driver uses
    def execute_stmt(self, sql: str, args: list[Any] | None = None,
                     named_args: list[tuple[str, Any]] | None = None, want_rows: bool = True) -> StmtResult:
        self.server.requests.append(("stmt", sql, tuple(args or ()) + tuple(v for _k, v in named_args or ())))
        self._transport(sql)
        conn = self._stream()
        cur = self._run(conn, sql, args, named_args)
        columns = [d[0] for d in cur.description] if cur.description else []
        rows = [tuple(r) for r in cur.fetchall()] if columns else []
        return StmtResult(columns=columns, rows=rows, affected_rows=max(cur.rowcount, 0),
                          last_insert_rowid=cur.lastrowid)

    def execute_pipeline(self, requests: list[dict[str, Any]],
                         track_autocommit: bool = True) -> list[dict[str, Any]]:
        results: list[dict[str, Any]] = []
        for request in requests:
            if request["type"] == "close":
                self.server.requests.append(("close", "", ()))
                if self.conn is not None:
                    self.conn.close()
                    self.conn = None
                results.append({"type": "ok", "response": {"type": "close"}})
                continue
            if request["type"] in ("execute", "batch"):
                results.append(self._statements(request))
                continue
            assert request["type"] == "sequence"
            self.server.requests.append(("sequence", request["sql"], ()))
            self._transport(request["sql"])
            conn = self._stream()
            try:
                for statement in _statements(request["sql"]):
                    self._run(conn, statement, None, None)
            except ServerError as exc:
                results.append({"type": "error", "error": {"message": str(exc), "code": exc.code}})
            else:
                results.append({"type": "ok", "response": {"type": "sequence"}})
        return results

    def _statement(self, stmt: dict[str, Any]) -> dict[str, Any]:
        args = [decode_value(a) for a in stmt.get("args") or []]
        named = [(n["name"], decode_value(n["value"])) for n in stmt.get("named_args") or []]
        self.server.requests.append(("pipeline", stmt["sql"], tuple(args) + tuple(v for _k, v in named)))
        cur = self._run(self._stream(), stmt["sql"], args, named)
        cols = [{"name": d[0]} for d in cur.description] if cur.description else []
        rows = [[encode_value(v) for v in r] for r in cur.fetchall()] if cols else []
        return {"cols": cols, "rows": rows if stmt.get("want_rows", True) else [],
                "affected_row_count": max(cur.rowcount, 0),
                "last_insert_rowid": None if cur.lastrowid is None else str(cur.lastrowid)}

    def _statements(self, request: dict[str, Any]) -> dict[str, Any]:
        """A pipeline ``execute`` or ``batch`` request, as the server answers it."""
        if request["type"] == "execute":
            self._transport(request["stmt"]["sql"])
            try:
                result = self._statement(request["stmt"])
                return {"type": "ok", "response": {"type": "execute", "result": result}}
            except ServerError as exc:
                return {"type": "error", "error": {"message": str(exc), "code": exc.code}}
        steps = request["batch"]["steps"]
        self._transport(steps[0]["stmt"]["sql"] if steps else "")
        results: list[dict[str, Any] | None] = []
        errors: list[dict[str, Any] | None] = []
        for step in steps:
            condition = step.get("condition")
            if condition is not None:
                assert condition["type"] == "ok" and condition["step"] < len(results)
                if results[condition["step"]] is None:          # skipped: the earlier step did not succeed
                    results.append(None)
                    errors.append(None)
                    continue
            try:
                results.append(self._statement(step["stmt"]))
                errors.append(None)
            except ServerError as exc:
                results.append(None)
                errors.append({"message": str(exc), "code": exc.code})
        return {"type": "ok", "response": {"type": "batch",
                                           "result": {"step_results": results, "step_errors": errors}}}

    def close(self) -> None:
        if self.conn is not None:
            self.execute_pipeline([{"type": "close"}])


@pytest.fixture
def turso(tmp_path, monkeypatch) -> FakeTurso:
    if driver_connection is None:
        pytest.skip("turso-serverless is not installed")
    server = FakeTurso(str(tmp_path / "turso-remote.db"))
    monkeypatch.setattr(driver_connection, "Session",
                        lambda url, auth_token=None: FakeSession(server, url, auth_token))
    # Undo the adapter's request-timeout shim after the test (it is process-wide by design).
    monkeypatch.setattr(driver_session, "urllib", urllib)
    yield server
    for session in server.sessions:
        if session.conn is not None:
            session.conn.close()
