"""SQLiteDatabase reports a locked or lost database as DatabaseUnavailableError, never a raw sqlite3 error."""
import sqlite3
from contextlib import closing

import pytest

from aegis.core.exceptions import DatabaseUnavailableError
from aegis.infrastructure.database.sqlite.database import SQLiteDatabase


@pytest.fixture
def path(tmp_path):
    return str(tmp_path / "availability.db")


def test_available_database_answers(path):
    with closing(SQLiteDatabase(path)) as db:
        assert db.is_available()


def test_a_locked_database_rejects_writes_as_unavailable_and_writes_nothing(path):
    with (closing(SQLiteDatabase(path, busy_timeout_s=0.05)) as db,
          closing(sqlite3.connect(path, isolation_level=None)) as other):
        other.execute("BEGIN EXCLUSIVE")                          # another process holds the write lock
        with (pytest.raises(DatabaseUnavailableError, match="unavailable or busy") as caught,
              db.write() as conn):
            conn.execute("CREATE TABLE probe (x INTEGER)")
        assert path not in str(caught.value)                      # no file path in the message
        assert isinstance(caught.value.__cause__, sqlite3.OperationalError)   # cause kept for the log
        other.execute("ROLLBACK")
        assert db.is_available()                                  # the connection itself is healthy
        assert db.query("SELECT name FROM sqlite_master WHERE name = 'probe'") == []
        with db.write() as conn:                                  # and writes work once the lock is gone
            conn.execute("CREATE TABLE probe (x INTEGER)")
        assert db.scalar("SELECT COUNT(*) FROM sqlite_master WHERE name = 'probe'") == 1


def test_a_closed_database_is_not_available(path):
    db = SQLiteDatabase(path)
    db.close()
    assert not db.is_available()
