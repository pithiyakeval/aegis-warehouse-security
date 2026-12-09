"""scripts/check_turso.py against the local stand-in server (conftest.py): it runs, never prints
the credentials or the host, writes nothing in read-only mode, and refuses --workflow on data."""
import importlib.util
from contextlib import closing
from pathlib import Path

import pytest

from aegis.bootstrap import container

pytest.importorskip("turso_serverless")

SCRIPT = Path(__file__).resolve().parents[3] / "scripts" / "check_turso.py"
URL = "libsql://aegis-test.example.turso.io"        # the stand-in server checks these (conftest.py)
TOKEN = "test-token-not-a-secret"


@pytest.fixture
def cli(turso, monkeypatch):
    monkeypatch.setenv("TURSO_DATABASE_URL", URL)
    monkeypatch.setenv("TURSO_AUTH_TOKEN", TOKEN)
    spec = importlib.util.spec_from_file_location("check_turso_cli", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    yield module
    assert container._SHARED_TURSO._open == {}


def output_of(capsys) -> str:
    captured = capsys.readouterr()
    text = captured.out + captured.err
    assert TOKEN not in text and "aegis-test.example" not in text
    return text


def test_the_read_only_check_reports_an_empty_database_and_writes_nothing(cli, turso, capsys):
    assert cli.main([]) == 0
    out = output_of(capsys)
    assert "provisions schema v" in out and "all checks passed" in out
    with closing(turso.raw()) as raw:
        assert raw.execute("SELECT COUNT(*) FROM sqlite_master").fetchone() == (0,)


def test_the_workflow_check_provisions_and_exercises_an_empty_database(cli, capsys):
    assert cli.main(["--workflow"]) == 0, output_of(capsys)
    out = output_of(capsys)
    for line in ("foreign keys enforced", "CHECK constraints enforced", "append-only audit trigger enforced",
                 "a failed write is rolled back", "mission and review stores share one connection"):
        assert f"PASS  {line}" in out


def test_the_workflow_check_refuses_a_database_with_missions(cli, capsys):
    assert cli.main(["--workflow"]) == 0
    capsys.readouterr()
    assert cli.main(["--workflow"]) == 2
    assert "Refusing --workflow" in output_of(capsys)


def test_an_unreachable_database_is_reported_without_the_address(cli, turso, capsys):
    turso.fail_next.append("SELECT 1")
    assert cli.main([]) == 1
    assert "FAIL  check aborted" in output_of(capsys)


def _snapshot(turso) -> list:
    with closing(turso.raw()) as raw:
        return list(raw.iterdump())


def _provisioned(turso) -> None:
    from aegis.infrastructure.database.turso.database import TursoDatabase
    TursoDatabase(URL, TOKEN).close()


def test_the_read_only_check_compares_a_provisioned_schema_and_changes_nothing(cli, turso, capsys):
    _provisioned(turso)
    before = _snapshot(turso)
    assert cli.main([]) == 0
    out = output_of(capsys)
    assert "PASS  schema objects present" in out
    assert "PASS  schema definitions match the SQLite migrations v1-v5" in out
    assert "PASS  existing rows satisfy every foreign key" in out
    assert "PRAGMA user_version reads 0; AEGIS records schema v5" in out and "read-only on Turso" in out
    assert _snapshot(turso) == before


def test_the_read_only_check_reports_missing_different_and_extra_objects(cli, turso, capsys):
    _provisioned(turso)
    with closing(turso.raw()) as raw:
        raw.execute("DROP TRIGGER incident_audit_no_update")
        raw.execute("DROP INDEX idx_missions_started")
        raw.execute("CREATE INDEX idx_missions_started ON missions(started_at, mission_id)")
        raw.execute("CREATE TABLE operator_scratch (id INTEGER)")
    before = _snapshot(turso)
    assert cli.main([]) == 1
    out = output_of(capsys)
    assert "FAIL  schema objects present - MISSING 1: trigger incident_audit_no_update" in out
    assert ("FAIL  schema definitions match the SQLite migrations v1-v5 - DIFFERENT 1: "
            "index idx_missions_started") in out
    assert "NOTE  objects not created by AEGIS (left untouched): table operator_scratch" in out
    assert _snapshot(turso) == before


def test_the_read_only_check_reports_existing_rows_that_break_a_foreign_key(cli, turso, capsys):
    _provisioned(turso)
    with closing(turso.raw()) as raw:                       # foreign keys OFF: as if written unchecked
        raw.execute("INSERT INTO video_frames (frame_id, mission_id, frame_number, timestamp, description, "
                    "source_id, processing_status, created_at) VALUES ('GHOST-F000001', 'GHOST', 1, "
                    "'2026-12-09T10:00:00', 'd', 's', 'PENDING', 't')")
    before = _snapshot(turso)
    assert cli.main([]) == 1
    out = output_of(capsys)
    assert "FAIL  existing rows satisfy every foreign key - 1 violation(s) in: video_frames" in out
    assert _snapshot(turso) == before


def test_the_read_only_check_reports_a_damaged_version_table(cli, turso, capsys):
    _provisioned(turso)
    with closing(turso.raw()) as raw:
        raw.execute("DROP TABLE _aegis_metadata")
        raw.execute("CREATE TABLE _aegis_metadata (id INTEGER, schema_version INTEGER)")
        raw.execute("INSERT INTO _aegis_metadata VALUES (1, 5), (2, 4)")
    assert cli.main([]) == 1
    assert "FAIL  _aegis_metadata holds exactly one version row - 2 row(s)" in output_of(capsys)
