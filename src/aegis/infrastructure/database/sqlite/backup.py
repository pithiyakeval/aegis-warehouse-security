"""A verified copy of a database file, taken before its schema is upgraded.

Migrations only add tables, columns and indexes, and each runs in one transaction,
so a failed upgrade already leaves the file as it was. The copy protects against
what a transaction cannot: a faulty migration that commits, or an operator who
needs the pre-upgrade file back.

The copy is written next to the database as

    <stem>.pre-v<target>-<UTC yyyymmddThhmmssZ>.backup.db

and is only accepted after it is checked: ``PRAGMA integrity_check`` is ``ok``, its
schema version is the source's, and every table holds the same rows (count and
content hash) as the source. The name ends in ``.db``, which the repository's
``.gitignore`` already excludes everywhere, so a backup is never tracked in Git.

In-memory and empty databases are not copied (there is nothing to lose).
"""
from __future__ import annotations

import hashlib
import logging
import sqlite3
import time
from collections.abc import Callable
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

from aegis.core.exceptions import DatabaseSchemaError

log = logging.getLogger(__name__)

Clock = Callable[[], datetime]

# sqlite3's backup() retries forever while the source is busy. The copy is bounded
# instead: past this many seconds it is abandoned and the upgrade refused.
BACKUP_TIMEOUT_S = 60.0
_PAGES_PER_STEP = 256


def database_file(db: sqlite3.Connection) -> Path | None:
    """The file behind the connection's main database, or None for an in-memory one."""
    for _seq, name, file in db.execute("PRAGMA database_list").fetchall():
        if name == "main":
            return Path(file) if file else None
    return None


def _user_tables(db: sqlite3.Connection) -> list[str]:
    rows = db.execute("SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name").fetchall()
    return [r[0] for r in rows if not r[0].startswith("sqlite_") or r[0] == "sqlite_sequence"]


def table_digests(db: sqlite3.Connection) -> dict[str, tuple[int, str]]:
    """(row count, SHA-256 of every row) per table, independent of physical row order."""
    digests: dict[str, tuple[int, str]] = {}
    for table in _user_tables(db):
        identifier = table.replace('"', '""')
        rows = sorted(repr(tuple(r)) for r in db.execute(f'SELECT * FROM "{identifier}"').fetchall())
        h = hashlib.sha256()
        for row in rows:
            h.update(row.encode("utf-8"))
            h.update(b"\n")
        digests[table] = (len(rows), h.hexdigest())
    return digests


def backup_path(source: Path, target_version: int, now: datetime) -> Path:
    stamp = now.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")
    base = f"{source.stem}.pre-v{target_version}-{stamp}"
    candidate = source.with_name(f"{base}.backup.db")
    n = 2
    while candidate.exists():                      # never overwrite an earlier backup
        candidate = source.with_name(f"{base}-{n}.backup.db")
        n += 1
    return candidate


def verify_backup(source: sqlite3.Connection, copy: Path) -> None:
    """Raise DatabaseSchemaError unless `copy` holds exactly what `source` holds."""
    with closing(sqlite3.connect(f"file:{copy.as_posix()}?mode=ro", uri=True)) as c:
        integrity = c.execute("PRAGMA integrity_check").fetchall()
        if integrity != [("ok",)]:
            raise DatabaseSchemaError(f"The backup {copy.name} failed its integrity check: {integrity[:3]}")
        source_version = source.execute("PRAGMA user_version").fetchone()[0]
        copy_version = c.execute("PRAGMA user_version").fetchone()[0]
        if copy_version != source_version:
            raise DatabaseSchemaError(
                f"The backup {copy.name} is at schema version {copy_version}, "
                f"the database at {source_version}.")
        expected, found = table_digests(source), table_digests(c)
        if found != expected:
            differing = sorted(t for t in expected.keys() | found.keys() if expected.get(t) != found.get(t))
            raise DatabaseSchemaError(f"The backup {copy.name} differs from the database in: "
                                      f"{', '.join(differing)}")


def backup_before_upgrade(db: sqlite3.Connection, target_version: int,
                          clock: Clock = lambda: datetime.now(UTC)) -> Path | None:
    """Copy and verify the database before it is upgraded to `target_version`.

    Called with the write lock held, so nothing changes between copy and upgrade.
    Returns the verified copy, or None when there is nothing to copy (in memory or
    empty). Raises DatabaseSchemaError, after removing any partial copy, when the
    copy cannot be written or verified: the caller must then not upgrade.
    """
    source = database_file(db)
    if source is None or not _user_tables(db):
        return None
    target = backup_path(source, target_version, clock())
    try:
        # Copy through a separate read-only connection: SQLite will not back up through
        # the connection holding the write lock. A reader may share the file while that
        # lock is held, and the lock keeps every other writer out until the upgrade ends.
        # Both connections are closed before the upgrade, which then needs the file alone.
        deadline = time.monotonic() + BACKUP_TIMEOUT_S

        def give_up_when_late(_status: int, _remaining: int, _total: int) -> None:
            if time.monotonic() > deadline:
                raise TimeoutError(f"the copy did not finish within {BACKUP_TIMEOUT_S:.0f}s")

        with closing(sqlite3.connect(f"file:{source.as_posix()}?mode=ro", uri=True)) as reader, \
                closing(sqlite3.connect(target)) as copy:
            reader.backup(copy, pages=_PAGES_PER_STEP, progress=give_up_when_late)
        verify_backup(db, target)
    except (sqlite3.Error, OSError, DatabaseSchemaError) as exc:
        target.unlink(missing_ok=True)
        raise DatabaseSchemaError(
            f"Upgrade to schema version {target_version} refused: no verified backup of {source.name} "
            f"could be made ({exc}). The database was not modified.") from exc
    log.info("database backed up before upgrade",
             extra={"backup": str(target), "schema_version": target_version})
    return target
