"""TursoDatabase over the real turso-serverless driver and a local stand-in server (see conftest.py).

What a live Turso database still has to confirm is listed in scripts/check_turso.py.
"""
import io
import sqlite3
import urllib.request
from contextlib import closing, suppress

import pytest

from aegis.core.exceptions import DatabaseSchemaError, DatabaseUnavailableError
from aegis.infrastructure.database.sqlite.schema import LATEST_VERSION, initialise
from aegis.infrastructure.database.turso.database import (
    HTTP_TIMEOUT_S,
    METADATA_TABLE,
    NOT_WRITTEN,
    OUTCOME_UNKNOWN,
    TursoDatabase,
    TursoUnavailableError,
    describe_error,
    expected_schema,
)

DETECTION = ("INSERT INTO detections (frame_id, ts, day, location, object_type, label, entity_key, "
             "visit_no, visit_start) VALUES (?, '2026-12-09T10:00:00', '2026-12-09', 'dock', 'person', "
             "'person', 'p', 1, '2026-12-09T10:00:00')")
FRAME = ("INSERT INTO frames (ts, day, location, raw_text, reader) "
         "VALUES ('2026-12-09T10:00:00', '2026-12-09', ?, 'text', 'keyword')")
driver_session = pytest.importorskip("turso_serverless.session")

URL = "libsql://aegis-test.example.turso.io"        # the stand-in server checks these (conftest.py)
TOKEN = "test-token-not-a-secret"
SCHEMA = "SELECT type, name, tbl_name, sql FROM sqlite_master WHERE name != ? ORDER BY type, name"


def migrated_sqlite_schema():
    with closing(sqlite3.connect(":memory:", isolation_level=None)) as local:
        initialise(local)
        return local.execute(SCHEMA, (METADATA_TABLE,)).fetchall()


@pytest.fixture
def db(turso):
    with closing(TursoDatabase(URL, TOKEN)) as database:
        yield database


# ---------------------------------------------------------------- provisioning and schema safety
def test_an_empty_database_gets_exactly_the_migrated_sqlite_schema_in_one_atomic_request(turso):
    with closing(TursoDatabase(URL, TOKEN)) as db:
        assert db.scalar("PRAGMA user_version") == LATEST_VERSION
        assert db.path == "turso://aegis-test.example.turso.io"
    provisioning = [sql for kind, sql, _args in turso.requests
                    if kind == "sequence" and "CREATE TABLE" in sql]
    assert len(provisioning) == 1
    assert provisioning[0].startswith("BEGIN IMMEDIATE") and provisioning[0].rstrip().endswith("COMMIT;")
    with closing(turso.raw()) as raw:
        assert raw.execute(SCHEMA, (METADATA_TABLE,)).fetchall() == migrated_sqlite_schema()
        version_rows = raw.execute(f"SELECT id, schema_version FROM {METADATA_TABLE}").fetchall()
        assert version_rows == [(1, LATEST_VERSION)]


def test_worker_refuses_empty_store_without_provisioning(turso):
    with pytest.raises(DatabaseSchemaError, match="existing evidence"):
        TursoDatabase(URL, TOKEN, provision=False)
    assert turso.count("sequence") == 0
    with closing(turso.raw()) as raw:
        assert raw.execute(SCHEMA, ("",)).fetchall() == []


def test_reopening_a_provisioned_database_verifies_it_and_changes_nothing(turso):
    TursoDatabase(URL, TOKEN).close()
    with closing(turso.raw()) as raw:
        before = raw.execute(SCHEMA, ("",)).fetchall()
    turso.requests.clear()
    with closing(TursoDatabase(URL, TOKEN)) as db:
        assert db.is_available()
    assert turso.count("sequence") == 0                            # no DDL on a second open
    with closing(turso.raw()) as raw:
        assert raw.execute(SCHEMA, ("",)).fetchall() == before


def test_a_non_empty_database_without_a_version_is_refused_and_left_untouched(turso):
    with closing(turso.raw()) as raw:
        raw.execute("CREATE TABLE customer_data (id INTEGER PRIMARY KEY)")
        raw.execute("INSERT INTO customer_data VALUES (7)")
    with pytest.raises(DatabaseSchemaError, match=r"not empty.*customer_data"):
        TursoDatabase(URL, TOKEN)
    with closing(turso.raw()) as raw:
        assert raw.execute("SELECT name FROM sqlite_master").fetchall() == [("customer_data",)]
        assert raw.execute("SELECT id FROM customer_data").fetchall() == [(7,)]


@pytest.mark.parametrize("version, message", [(3, "not upgraded automatically"),
                                              (LATEST_VERSION + 1, "only knows up to")])
def test_an_older_or_newer_schema_version_is_refused_and_left_untouched(turso, version, message):
    with closing(turso.raw()) as raw:
        raw.execute(f"CREATE TABLE {METADATA_TABLE} (id INTEGER PRIMARY KEY CHECK (id = 1), "
                    "schema_version INTEGER NOT NULL)")
        raw.execute(f"INSERT INTO {METADATA_TABLE} VALUES (1, ?)", (version,))
        raw.execute("CREATE TABLE missions (mission_id TEXT PRIMARY KEY)")
        before = raw.execute(SCHEMA, ("",)).fetchall()
    with pytest.raises(DatabaseSchemaError, match=message):
        TursoDatabase(URL, TOKEN)
    with closing(turso.raw()) as raw:
        assert raw.execute(SCHEMA, ("",)).fetchall() == before
        assert raw.execute(f"SELECT schema_version FROM {METADATA_TABLE}").fetchone() == (version,)


def test_a_latest_version_database_missing_an_object_is_refused(turso):
    TursoDatabase(URL, TOKEN).close()
    with closing(turso.raw()) as raw:
        raw.execute("DROP TRIGGER incident_audit_no_delete")
    with pytest.raises(DatabaseSchemaError, match=r"lacks 1 expected object.*incident_audit_no_delete"):
        TursoDatabase(URL, TOKEN)


def test_a_failed_provisioning_rolls_back_completely(turso):
    turso.refuse_sql.append("CREATE TABLE incident_audit")        # e.g. a feature the server rejects
    with pytest.raises(DatabaseUnavailableError):
        TursoDatabase(URL, TOKEN)
    with closing(turso.raw()) as raw:                              # not even the version row survives
        assert raw.execute("SELECT name FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'").fetchall() == []
    turso.refuse_sql.clear()
    with closing(TursoDatabase(URL, TOKEN)) as db:                  # and a later open provisions normally
        assert db.scalar("PRAGMA user_version") == LATEST_VERSION


def test_an_unknown_provisioning_outcome_is_resolved_by_reading_the_database_again(turso):
    turso.fail_next.append("BEGIN IMMEDIATE")      # the provisioning request times out before it runs
    with closing(TursoDatabase(URL, TOKEN)) as db:  # retried once on a new stream
        assert db.scalar("PRAGMA user_version") == LATEST_VERSION


def test_the_schema_version_cannot_be_written_with_pragma(db):
    with pytest.raises(DatabaseUnavailableError), db.write() as tx:
        tx.execute("PRAGMA user_version = 1")
    assert db.scalar("PRAGMA user_version") == LATEST_VERSION


def test_expected_schema_is_the_complete_migrated_schema():
    names = {(t, n) for t, n, _sql in expected_schema()}
    migrated = {(t, n) for t, n, _tbl, _sql in migrated_sqlite_schema() if not n.startswith("sqlite_")}
    assert names == migrated
    assert all("IF NOT EXISTS" not in sql.upper() for _t, _n, sql in expected_schema())


# ---------------------------------------------------------------- rows, parameters, errors
def test_rows_are_readable_by_column_name_and_by_index_and_parameters_are_bound(db):
    hostile = "dock'); DROP TABLE frames; --"
    with db.write() as tx:
        cur = tx.execute(FRAME, (hostile,))
        assert cur.rowcount == 1 and cur.lastrowid == 1
    row = db.query("SELECT id, location FROM frames WHERE location = ?", (hostile,))[0]
    assert (row["id"], row["location"]) == (1, hostile)
    assert (row[0], row[1]) == (1, hostile)
    assert tuple(row) == (1, hostile) and row.keys() == ["id", "location"]
    assert db.scalar("SELECT COUNT(*) FROM frames WHERE location = :loc", {"loc": hostile}) == 1


def test_executemany_writes_every_row_in_the_transaction(db):
    with db.write() as tx:
        cur = tx.executemany(FRAME, [("a",), ("b",), ("c",)])
        assert cur.rowcount == 3
    assert [r["location"] for r in db.query("SELECT location FROM frames ORDER BY id")] == ["a", "b", "c"]


def test_constraint_failures_are_sqlite_integrity_errors_and_roll_the_write_back(db):
    with db.write() as tx:
        tx.execute(FRAME, ("dock",))
    with pytest.raises(sqlite3.IntegrityError, match=r"UNIQUE|PRIMARY KEY"), db.write() as tx:
        tx.execute(FRAME, ("gate",))
        tx.execute("INSERT INTO frames (id, ts, day, location, raw_text, reader) "
                   "SELECT id, ts, day, location, raw_text, reader FROM frames WHERE id = 1")
    assert [r[0] for r in db.query("SELECT location FROM frames")] == ["dock"]     # 'gate' rolled back


def test_sql_errors_are_reported_as_unavailable_without_sql_or_paths(db):
    with pytest.raises(DatabaseUnavailableError, match="unavailable or busy") as caught:
        db.query("SELECT * FROM no_such_table")
    assert "no_such_table" not in str(caught.value) and URL not in str(caught.value)
    assert isinstance(caught.value.__cause__, sqlite3.OperationalError)


# ---------------------------------------------------------------- transactions
def test_a_write_commits_atomically_and_an_exception_rolls_everything_back(db):
    with db.write() as tx:
        tx.execute(FRAME, ("dock",))
    with pytest.raises(RuntimeError, match="force rollback"), db.write() as tx:
        tx.execute("DELETE FROM frames")
        tx.execute(FRAME, ("gate",))
        raise RuntimeError("force rollback")
    assert [r[0] for r in db.query("SELECT location FROM frames")] == ["dock"]
    assert db.is_available()


def test_foreign_keys_are_enforced_in_every_write(db, turso):
    with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"), db.write() as tx:
        tx.execute(DETECTION, (999,))
    assert db.scalar("SELECT COUNT(*) FROM detections") == 0


def test_foreign_keys_stay_enforced_on_a_new_stream_after_the_old_one_expired(db, turso):
    turso.expire_streams()                       # the new stream starts with foreign keys OFF
    with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"), db.write() as tx:
        tx.execute(DETECTION, (999,))
    assert db.scalar("SELECT COUNT(*) FROM detections") == 0


def test_a_write_is_refused_if_the_server_ignores_foreign_keys(db, turso):
    turso.ignore_foreign_keys_pragma = True
    turso.expire_streams()                       # a new stream, where the pragma now has no effect
    with pytest.raises(DatabaseSchemaError, match="Foreign-key"), db.write() as tx:
        tx.execute(FRAME, ("dock",))
    assert not turso.sent("dock")
    assert db.scalar("SELECT COUNT(*) FROM frames") == 0


def test_a_server_that_ignores_foreign_keys_can_be_opened_but_never_written(turso):
    TursoDatabase(URL, TOKEN).close()            # provisioned
    turso.ignore_foreign_keys_pragma = True
    with closing(TursoDatabase(URL, TOKEN)) as db:   # opening only reads, so it is not refused...
        assert db.scalar("SELECT COUNT(*) FROM frames") == 0
        with pytest.raises(DatabaseSchemaError, match="Foreign-key"), db.write() as tx:
            tx.execute(FRAME, ("dock",))         # ...but the first write is, before anything is sent
    assert not turso.sent("dock")
    with closing(turso.raw()) as raw:
        assert raw.execute("SELECT COUNT(*) FROM frames").fetchone() == (0,)


def test_opening_sends_no_foreign_key_pragma_and_the_first_write_still_enforces_them(turso):
    TursoDatabase(URL, TOKEN).close()
    turso.requests.clear()
    with closing(TursoDatabase(URL, TOKEN)) as db:
        assert not any("foreign_keys" in sql.casefold() for _kind, sql, _args in turso.requests)
        turso.expire_streams()                   # the write runs on a fresh stream: foreign keys OFF
        with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"), db.write() as tx:
            tx.execute(DETECTION, (999,))
        assert db.scalar("SELECT COUNT(*) FROM detections") == 0


# ---------------------------------------------------------------- read-only token
def test_a_read_only_token_opens_a_provisioned_database_and_reads(turso):
    with closing(TursoDatabase(URL, TOKEN)) as writer, writer.write() as tx:
        tx.execute(FRAME, ("dock",))
    with closing(turso.raw()) as raw:
        before = raw.execute(SCHEMA, ("",)).fetchall()
    turso.read_only_token = True
    turso.requests.clear()
    with closing(TursoDatabase(URL, TOKEN)) as db:
        assert db.is_available()
        assert db.scalar("PRAGMA user_version") == LATEST_VERSION
        assert [r["location"] for r in db.query("SELECT location FROM frames")] == ["dock"]
    assert turso.count("sequence") == 0          # no script, no DDL, no transaction
    with closing(turso.raw()) as raw:
        assert raw.execute(SCHEMA, ("",)).fetchall() == before


def test_a_read_only_token_cannot_write_and_nothing_is_stored(turso):
    TursoDatabase(URL, TOKEN).close()
    turso.read_only_token = True
    with closing(TursoDatabase(URL, TOKEN)) as db:
        with pytest.raises(DatabaseUnavailableError), db.write() as tx:
            tx.execute(FRAME, ("dock",))
        assert not turso.sent("dock")            # refused at BEGIN: the statement was never sent
        assert db.is_available()                 # and reads still work afterwards
    with closing(turso.raw()) as raw:
        assert raw.execute("SELECT COUNT(*) FROM frames").fetchone() == (0,)


def test_a_read_only_token_on_an_empty_database_is_refused_and_provisions_nothing(turso):
    turso.read_only_token = True
    with pytest.raises(TursoUnavailableError) as caught:
        TursoDatabase(URL, TOKEN)
    # Provisioning was sent, so the open cannot claim on its own that nothing was stored.
    assert (caught.value.stage, caught.value.outcome) == ("open", OUTCOME_UNKNOWN)
    with closing(turso.raw()) as raw:
        assert raw.execute("SELECT name FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'").fetchall() == []


def test_executemany_is_one_request_and_stops_at_the_first_failing_row(db, turso):
    turso.requests.clear()
    with db.write() as tx:
        assert tx.executemany(FRAME, [(f"loc-{i}",) for i in range(40)]).rowcount == 40
    assert sum(1 for kind, *_ in turso.requests if kind == "pipeline") == 40 + 1   # 40 rows + the FK check
    assert turso.count("stmt") == 1                                                # only COMMIT
    with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"), db.write() as tx:
        tx.executemany(DETECTION, [(1,), (999,), (2,)])
    assert not turso.sent(2)                                   # the row after the failure never ran
    assert db.scalar("SELECT COUNT(*) FROM detections") == 0   # and the transaction rolled back


def test_reads_and_the_start_of_a_write_survive_an_expired_stream(db, turso):
    with db.write() as tx:
        tx.execute(FRAME, ("dock",))
    turso.expire_streams()
    assert db.scalar("SELECT COUNT(*) FROM frames") == 1           # one failed request, then a new stream
    turso.expire_streams()
    with db.write() as tx:
        tx.execute(FRAME, ("gate",))
    assert db.scalar("SELECT COUNT(*) FROM frames") == 2


def test_a_transaction_lost_mid_write_writes_nothing_and_never_autocommits_the_rest(db, turso):
    with pytest.raises(DatabaseUnavailableError), db.write() as tx:
        tx.execute(FRAME, ("first",))
        turso.expire_streams()                     # the server drops the stream and its transaction
        tx.execute(FRAME, ("second",))             # fails: the stream is gone
        tx.execute(FRAME, ("third",))              # never sent
    assert db.scalar("SELECT COUNT(*) FROM frames") == 0
    assert turso.sent("second") and not turso.sent("third")


def test_a_statement_after_a_lost_transaction_is_not_sent(db, turso):
    with pytest.raises(DatabaseUnavailableError), db.write() as tx:
        tx.execute(FRAME, ("first",))
        turso.expire_streams()
        with suppress(sqlite3.OperationalError):   # even if a caller swallowed this failure...
            tx.execute(FRAME, ("second",))
        tx.execute(FRAME, ("third",))              # ...the next statement is refused, not auto-committed
    assert db.scalar("SELECT COUNT(*) FROM frames") == 0
    assert turso.sent("second") and not turso.sent("third")


def test_a_commit_with_an_unknown_outcome_is_reported_as_such(db, turso):
    turso.fail_next.append("COMMIT")
    with pytest.raises(DatabaseUnavailableError, match="may or may not have been stored"), db.write() as tx:
        tx.execute(FRAME, ("dock",))
    assert db.is_available()


def test_a_closed_database_is_not_available_and_writes_nothing(turso):
    db = TursoDatabase(URL, TOKEN)
    db.close()
    assert not db.is_available()
    turso.requests.clear()
    with pytest.raises(sqlite3.ProgrammingError, match="closed"), db.write() as tx:
        tx.executemany(FRAME, [("after-close",)])
    assert turso.requests == []


# ---------------------------------------------------------------- HTTP timeout
def test_every_driver_request_has_a_timeout(turso, monkeypatch):
    TursoDatabase(URL, TOKEN).close()            # installs the timeout on the driver's urllib use
    seen = {}

    class Response(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    def fake_urlopen(request, *args, **kwargs):
        seen["timeout"] = kwargs.get("timeout")
        seen["authorization"] = request.get_header("Authorization")
        return Response(b'{"baton": null, "base_url": null, "results": [{"type": "ok", "response": '
                        b'{"type": "get_autocommit", "is_autocommit": true}}]}')

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    driver_session.Session(URL, auth_token=TOKEN).execute_pipeline([])
    assert seen == {"timeout": HTTP_TIMEOUT_S, "authorization": f"Bearer {TOKEN}"}


def test_a_timed_out_request_is_a_failed_request_not_a_hang(turso, monkeypatch):
    TursoDatabase(URL, TOKEN).close()

    def timed_out(request, *args, **kwargs):
        raise TimeoutError("timed out")

    monkeypatch.setattr(urllib.request, "urlopen", timed_out)
    with pytest.raises(driver_session.ProtocolError, match="failed"):
        driver_session.Session(URL, auth_token=TOKEN).execute_pipeline([])


# ---------------------------------------------------------------- schema comparison
def test_schema_differences_ignore_whitespace_but_not_meaning():
    from aegis.infrastructure.database.turso.database import schema_differences

    schema = expected_schema()
    reformatted = [(t, n, "  " + "\n   ".join(s.split()) + " ") for t, n, s in schema]
    assert schema_differences(schema, reformatted).compatible

    name = "missions"
    lowered = [(t, n, s.replace("'CREATED'", "'created'") if n == name else s) for t, n, s in schema]
    diff = schema_differences(schema, lowered)                     # a CHECK literal changed: not compatible
    assert diff.different == ("table missions",) and not diff.compatible

    internal = [*schema, ("table", "sqlite_sequence", "CREATE TABLE sqlite_sequence(name,seq)"),
                ("table", METADATA_TABLE, "CREATE TABLE x (id)"), ("index", "sqlite_autoindex_x_1", None),
                ("table", "customer_data", "CREATE TABLE customer_data (id)")]
    diff = schema_differences(schema, internal)
    assert diff.compatible and diff.extra == ("table customer_data",)

    diff = schema_differences(schema, [row for row in schema if row[1] != "rule_hit_basis"])
    assert diff.missing == ("table rule_hit_basis",) and not diff.compatible


def test_a_definition_that_differs_is_reported_but_not_refused_or_changed(turso, caplog):
    TursoDatabase(URL, TOKEN).close()
    with closing(turso.raw()) as raw:
        raw.execute("DROP INDEX idx_missions_started")
        raw.execute("CREATE INDEX idx_missions_started ON missions(started_at, mission_id)")
        before = raw.execute(SCHEMA, ("",)).fetchall()
    with caplog.at_level("WARNING"), closing(TursoDatabase(URL, TOKEN)) as db:
        assert db.is_available()
    warning = next(r for r in caplog.records if "definitions differ" in r.getMessage())
    assert warning.objects == ["index idx_missions_started"]
    with closing(turso.raw()) as raw:
        assert raw.execute(SCHEMA, ("",)).fetchall() == before


# ---------------------------------------------------------------- secret-safe failure diagnostics
UNAVAILABLE = "The database is unavailable or busy. Try again shortly."
COMMIT_UNKNOWN = ("The database did not confirm the save, so it may or may not have been stored. "
                  "Reload to check before trying again.")
HOST = "aegis-test.example.turso.io"
JWT = "eyJhbGciOiJFZERTQSIsInR5cCI6IkpXVCJ9.eyJhIjoicm8iLCJpZCI6ImFiYyJ9.c2lnbmF0dXJlLW5vdC1yZWFs"
NEVER_SHOWN = (URL, HOST, "example.turso.io", TOKEN, "eyJ")


def assert_secret_free(*texts):
    for text in texts:
        for secret in NEVER_SHOWN:
            assert secret not in text, f"{secret!r} leaked into {text!r}"


def logged_extras(caplog) -> str:
    """Every log record's message and structured fields, as one text to search."""
    return "\n".join(f"{r.getMessage()} {r.__dict__!r}" for r in caplog.records)


def test_a_write_refused_by_a_read_only_token_says_where_and_why_without_secrets(turso, caplog):
    TursoDatabase(URL, TOKEN).close()
    turso.read_only_token = True
    with closing(TursoDatabase(URL, TOKEN)) as db, caplog.at_level("INFO"), \
            pytest.raises(DatabaseUnavailableError) as caught, db.write() as tx:
        tx.execute(FRAME, ("dock",))
    error = caught.value
    assert isinstance(error, TursoUnavailableError)
    assert str(error) == UNAVAILABLE                                   # the public message is unchanged
    assert (error.stage, error.outcome, error.retried) == ("begin", NOT_WRITTEN, True)
    assert error.diagnostic == ("OperationalError[SQLITE_AUTH]: Authorization forbidden: "
                                "the token is read-only")                # the server's code survives
    logged = [r for r in caplog.records if getattr(r, "stage", None) == "begin"]
    assert [r.diagnostic for r in logged] == [error.diagnostic] and logged[0].levelname == "WARNING"
    assert_secret_free(error.diagnostic, logged_extras(caplog))
    assert not turso.sent("dock")


def test_a_lost_request_is_described_without_urls_hosts_or_credentials(db, turso, caplog):
    turso.transport_error = (f"request to https://{HOST}/v3/pipeline failed: rejected; Authorization: "
                             f"Bearer {JWT}; auth_token={TOKEN}; host {HOST}; baton {'b' * 48}")
    turso.fail_next += ["PRAGMA FOREIGN_KEYS", "PRAGMA FOREIGN_KEYS"]      # the begin, and its one retry
    with caplog.at_level("INFO"), pytest.raises(TursoUnavailableError) as caught, db.write() as tx:
        tx.execute(FRAME, ("dock",))
    error = caught.value
    assert (error.stage, error.outcome, error.retried) == ("begin", NOT_WRITTEN, True)
    assert error.diagnostic == ("OperationalError: request to <url> failed: rejected; Authorization: "
                                "Bearer <redacted> auth_token=<redacted> host <host>; baton <redacted>")
    assert_secret_free(error.diagnostic, logged_extras(caplog))
    assert "b" * 48 not in logged_extras(caplog)
    assert db.scalar("SELECT COUNT(*) FROM frames") == 0


def test_parameter_values_never_appear_in_a_diagnostic_even_if_the_server_echoes_them(db, turso, caplog):
    turso.echo_values_in_errors = True
    secret, number = "card 4111-1111-1111-1111", 987654
    with caplog.at_level("INFO"):
        with pytest.raises(TursoUnavailableError) as in_statement, db.write() as tx:
            tx.execute("INSERT INTO no_such_table VALUES (?, ?)", (secret, number))
        with pytest.raises(TursoUnavailableError) as in_batch, db.write() as tx:
            tx.executemany("INSERT INTO no_such_table VALUES (?)", [(secret,), ("second-secret",)])
        with pytest.raises(TursoUnavailableError) as in_read:
            db.query("SELECT * FROM no_such_table WHERE a = :a", {"a": secret})
    statement, batch, read = in_statement.value, in_batch.value, in_read.value
    assert (statement.stage, statement.outcome, statement.retried) == ("statement", NOT_WRITTEN, False)
    assert (batch.stage, read.stage, read.retried) == ("statement", "read", True)
    for error in (statement, batch, read):
        assert str(error) == UNAVAILABLE
        assert error.diagnostic.startswith("OperationalError[SQLITE_ERROR]: no such table: no_such_table")
        assert "(values: " in error.diagnostic                   # the echo was there, its values were not
        for value in (secret, "4111", str(number), "second-secret"):
            assert value not in error.diagnostic
            assert value not in logged_extras(caplog)


def test_a_commit_the_server_refused_is_a_confirmed_failure_that_stored_nothing(db, turso):
    turso.refuse_sql.append("COMMIT")
    with pytest.raises(TursoUnavailableError) as caught, db.write() as tx:
        tx.execute(FRAME, ("dock",))
    turso.refuse_sql.clear()
    assert str(caught.value) == UNAVAILABLE
    assert (caught.value.stage, caught.value.outcome) == ("commit", NOT_WRITTEN)
    assert db.scalar("SELECT COUNT(*) FROM frames") == 0


@pytest.mark.parametrize("stored", [True, False], ids=["committed-then-lost", "lost-before-commit"])
def test_a_commit_without_an_answer_is_unknown_whether_or_not_it_was_stored(db, turso, stored):
    is_commit = lambda sql, _args: sql.strip().upper() == "COMMIT"          # noqa: E731
    if stored:
        turso.lose_response_when = is_commit         # the server committed; the client never heard
    else:
        turso.fail_when = is_commit                  # the request died before the server ran it
    with pytest.raises(TursoUnavailableError) as caught, db.write() as tx:
        tx.execute(FRAME, ("dock",))
    turso.lose_response_when = turso.fail_when = None
    error = caught.value
    assert str(error) == COMMIT_UNKNOWN                                    # the public message is unchanged
    assert (error.stage, error.outcome, error.retried) == ("commit", OUTCOME_UNKNOWN, False)
    assert db.scalar("SELECT COUNT(*) FROM frames") == (1 if stored else 0)   # only a re-read can tell


def test_an_open_that_fails_reports_its_stage_and_logs_no_secret(turso, caplog):
    TursoDatabase(URL, TOKEN).close()
    turso.transport_error = f"request to https://{HOST}/v3/cursor failed: <urlopen error timed out>"
    turso.fail_next += ["SELECT 1 FROM SQLITE_MASTER"] * 2
    with caplog.at_level("INFO"), pytest.raises(TursoUnavailableError) as caught:
        TursoDatabase(URL, TOKEN)
    error = caught.value
    assert str(error) == UNAVAILABLE
    assert (error.stage, error.outcome, error.retried) == ("open", NOT_WRITTEN, True)
    assert error.diagnostic == "OperationalError: request to <url> failed: <urlopen error timed out>"
    opened = [r for r in caplog.records if r.getMessage() == "turso database could not be opened"]
    assert len(opened) == 1 and opened[0].levelname == "ERROR" and opened[0].stage == "open"
    assert_secret_free(logged_extras(caplog))


def test_describe_error_keeps_the_useful_part_of_a_message():
    error = sqlite3.OperationalError("FOREIGN KEY constraint failed near 'x''y' at token  limit")
    assert describe_error(error) == ("OperationalError: FOREIGN KEY constraint failed near '...' "
                                     "at token limit")
    assert len(describe_error(sqlite3.OperationalError("word " * 200))) < 270
