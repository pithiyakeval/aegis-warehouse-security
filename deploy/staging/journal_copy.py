"""Verified offline restore or online snapshot to a NEW private journal file only."""
import os
import sqlite3
import sys
import tempfile
from contextlib import closing
from pathlib import Path

from aegis.infrastructure.database.sqlite.investigation_journal import APP_ID


def verify(db: sqlite3.Connection) -> None:
    if db.execute("PRAGMA application_id").fetchone() != (APP_ID,) or (
            db.execute("PRAGMA user_version").fetchone() != (1,)):
        raise ValueError("Unexpected database")
    tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if not {"runs", "threads", "analyst_jobs", "worker_activity"} <= tables:
        raise ValueError("Missing journal tables")
    if (db.execute("PRAGMA integrity_check").fetchall() != [("ok",)]
            or db.execute("PRAGMA foreign_key_check").fetchone()):
        raise ValueError("Journal integrity failure")


def snapshot(source: Path, destination: Path) -> None:
    if not source.is_file() or source.is_symlink():
        raise ValueError("Expected existing journal")
    parent = destination.parent.resolve(strict=True)
    if os.name == "posix" and parent.stat().st_mode & 0o077:
        raise ValueError("Destination must be private")
    for suffix in ("", "-wal", "-shm", "-journal"):
        if os.path.lexists(str(destination) + suffix):
            raise FileExistsError("Never overwrite existing files")
    with tempfile.TemporaryDirectory(dir=parent) as scratch:
        staged = Path(scratch) / "verified.sqlite3"
        with closing(sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True)) as src:
            verify(src)
            with closing(sqlite3.connect(staged)) as out:
                src.backup(out)
                verify(out)
        staged.chmod(0o600)
        with staged.open("r+b") as stream:
            os.fsync(stream.fileno())
        # Atomic no-replace publication on the same filesystem.
        os.link(staged, destination)
        if os.name == "posix":
            fd = os.open(parent, os.O_RDONLY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)


if __name__ == "__main__":
    try:
        source_arg, target_arg = sys.argv[1:]
        snapshot(Path(source_arg), Path(target_arg))
    except Exception:
        raise SystemExit("Copy failed. Check database identity, integrity and private destination.") from None
    print("Verified private journal copy.")
