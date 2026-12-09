"""OPT-IN tests against a REAL Turso database. Skipped unless explicitly enabled.

    AEGIS_LIVE_TURSO_TESTS=1                  read-only checks of the configured database:
                                              schema version, every object and definition,
                                              foreign keys of existing rows, the adapter opens
                                              without changing anything. Never provisions.
    AEGIS_LIVE_TURSO_SCRATCH=1 (in addition)  ALSO WRITES: transactions, rollback, integrity
                                              errors, concurrency. Refused on any database that
                                              holds missions; use a throwaway database
                                              (``turso db create aegis-scratch``), never production.

Credentials come from TURSO_DATABASE_URL / TURSO_AUTH_TOKEN and are never printed.
"""
from __future__ import annotations

import os
import sqlite3
import threading
import uuid
from collections.abc import Iterator
from contextlib import closing
from typing import Any

import pytest

from aegis.core.config import Settings
from aegis.infrastructure.database.sqlite.schema import LATEST_VERSION
from aegis.infrastructure.database.turso.database import (
    METADATA_TABLE,
    TursoDatabase,
    _load_driver,
    expected_schema,
    schema_differences,
)

LIVE = os.environ.get("AEGIS_LIVE_TURSO_TESTS") == "1"
SCRATCH = LIVE and os.environ.get("AEGIS_LIVE_TURSO_SCRATCH") == "1"
pytestmark = pytest.mark.skipif(not LIVE, reason="live Turso test: set AEGIS_LIVE_TURSO_TESTS=1 and the "
                                                 "TURSO_* credentials")
NOTE = ("INSERT INTO incident_notes (incident_reference, author, text, created_at) "
        "VALUES (?, 'live-test', ?, 't')")


def _credentials() -> tuple[str, str]:
    settings = Settings.from_env()
    if not settings.turso_database_url or not settings.turso_auth_token:
        pytest.fail("AEGIS_LIVE_TURSO_TESTS=1 but TURSO_DATABASE_URL / TURSO_AUTH_TOKEN are not set")
    return settings.turso_database_url, settings.turso_auth_token


@pytest.fixture(scope="module")
def raw() -> Iterator[Any]:
    """A plain driver connection: reads only."""
    url, token = _credentials()
    conn = _load_driver().connect(url, auth_token=token, isolation_level=None)
    try:
        yield conn
    finally:
        conn.close()


def _version(raw: Any) -> int:
    names = {str(r[0]) for r in raw.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()}
    if METADATA_TABLE not in names:
        return 0
    row = raw.execute(f"SELECT schema_version FROM {METADATA_TABLE} WHERE id = 1").fetchone()
    return 0 if row is None else int(row[0])


@pytest.fixture(scope="module")
def provisioned(raw: Any) -> int:
    version = _version(raw)
    if version == 0:
        pytest.skip("the database has no AEGIS schema; the read-only tests never provision it")
    return version


# ---------------------------------------------------------------- read-only
def test_live_schema_version_is_recorded_once_and_is_the_latest(raw, provisioned):
    rows = raw.execute(f"SELECT id, schema_version FROM {METADATA_TABLE}").fetchall()
    assert [tuple(r) for r in rows] == [(1, LATEST_VERSION)]


def test_live_raw_user_version_is_not_the_schema_version_source(raw, provisioned):
    """Turso Cloud makes PRAGMA user_version read-only, so it reads 0 there; AEGIS uses its own table."""
    raw_version = int(raw.execute("PRAGMA user_version").fetchone()[0])
    assert raw_version in (0, LATEST_VERSION)


def test_live_schema_matches_the_sqlite_migrations(raw, provisioned):
    found = raw.execute("SELECT type, name, sql FROM sqlite_master").fetchall()
    diff = schema_differences(expected_schema(), found)
    assert diff.missing == ()
    assert diff.different == ()


def test_live_existing_rows_satisfy_every_foreign_key(raw, provisioned):
    try:
        violations = raw.execute("PRAGMA foreign_key_check").fetchall()
    except Exception as exc:              # an unsupported pragma is reported, not hidden
        pytest.skip(f"PRAGMA foreign_key_check is not available on this server ({type(exc).__name__})")
    assert violations == []


def test_live_adapter_opens_reads_and_changes_no_schema(raw, provisioned):
    before = sorted(tuple(r) for r in raw.execute("SELECT type, name, sql FROM sqlite_master").fetchall())
    url, token = _credentials()
    with closing(TursoDatabase(url, token)) as db:
        assert db.is_available()
        assert db.scalar("PRAGMA user_version") == LATEST_VERSION   # answered from the metadata table
        assert db.path.startswith("turso://") and token not in db.path
        assert isinstance(db.scalar("SELECT COUNT(*) FROM missions"), int)
    after = sorted(tuple(r) for r in raw.execute("SELECT type, name, sql FROM sqlite_master").fetchall())
    assert after == before


# ---------------------------------------------------------------- writes: throwaway databases only
@pytest.fixture
def scratch(raw: Any) -> Iterator[tuple[TursoDatabase, str]]:
    if not SCRATCH:
        pytest.skip("writes to Turso: set AEGIS_LIVE_TURSO_SCRATCH=1 with a throwaway database")
    if _version(raw) and int(raw.execute("SELECT COUNT(*) FROM missions").fetchone()[0]):
        pytest.skip("refusing to write: this database holds missions (use a throwaway database)")
    url, token = _credentials()
    marker = f"live-test-{uuid.uuid4().hex}"
    db = TursoDatabase(url, token)                 # provisions an EMPTY scratch database
    try:
        yield db, marker
    finally:
        with db.write() as tx:                     # remove what the test committed (notes are deletable)
            tx.execute("DELETE FROM incident_notes WHERE incident_reference = ?", (marker,))
        db.close()


def _notes(db: TursoDatabase, marker: str) -> int:
    return int(db.scalar("SELECT COUNT(*) FROM incident_notes WHERE incident_reference = ?", (marker,)))


def test_live_a_write_commits_and_a_failed_write_rolls_back(scratch):
    db, marker = scratch
    with db.write() as tx:
        tx.execute(NOTE, (marker, "kept"))
    with pytest.raises(RuntimeError), db.write() as tx:
        tx.execute(NOTE, (marker, "discarded"))
        raise RuntimeError("rollback probe")
    rows = db.query("SELECT text FROM incident_notes WHERE incident_reference = ?", (marker,))
    assert rows[0]["text"] == "kept"
    assert _notes(db, marker) == 1


@pytest.mark.parametrize("sql, args", [
    # foreign key: a detection of a frame that does not exist
    ("INSERT INTO detections (frame_id, ts, day, location, object_type, label, entity_key, visit_no, "
     "visit_start) VALUES (?, 't', 'd', 'l', 'o', 'l', 'k', 1, 't')", (987654321,)),
    # CHECK constraint: an empty author
    ("INSERT INTO incident_notes (incident_reference, author, text, created_at) VALUES (?, '', 'x', 't')",
     ("{marker}",)),
])
def test_live_constraint_failures_are_integrity_errors_and_write_nothing(scratch, sql, args):
    db, marker = scratch
    args = tuple(a.format(marker=marker) if isinstance(a, str) else a for a in args)
    with pytest.raises(sqlite3.IntegrityError), db.write() as tx:
        tx.execute(NOTE, (marker, "before the failure"))
        tx.execute(sql, args)
    assert _notes(db, marker) == 0                                 # the whole transaction was rolled back


def test_live_the_append_only_audit_trigger_is_enforced(scratch):
    db, marker = scratch
    with pytest.raises(sqlite3.IntegrityError, match="append-only"), db.write() as tx:
        tx.execute("INSERT INTO incident_audit (incident_reference, action, actor, detail, created_at) "
                   "VALUES (?, 'NOTE_ADDED', 'live-test', 'probe', 't')", (marker,))
        tx.execute("DELETE FROM incident_audit WHERE incident_reference = ?", (marker,))
    assert db.scalar("SELECT COUNT(*) FROM incident_audit WHERE incident_reference = ?", (marker,)) == 0


def test_live_concurrent_writes_through_one_adapter_stay_whole(scratch):
    db, marker = scratch
    errors: list[BaseException] = []

    def worker(n: int) -> None:
        try:
            for i in range(3):
                with db.write() as tx:
                    tx.execute(NOTE, (marker, f"{n}-{i}-a"))
                    tx.execute(NOTE, (marker, f"{n}-{i}-b"))
        except BaseException as exc:      # collected and asserted below
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(n,)) for n in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=300)
    assert not errors, [type(e).__name__ for e in errors]
    assert _notes(db, marker) == 4 * 3 * 2
