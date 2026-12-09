"""scripts/analyse_mission.py: repeatable, honest about limitations, and safe with bad input."""
import importlib.util
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from aegis.bootstrap.container import DEMO_MISSION_ID, build_video_intelligence
from aegis.domain.video import VideoMission

SCRIPT = Path(__file__).resolve().parents[3] / "scripts" / "analyse_mission.py"


def load_cli():
    spec = importlib.util.spec_from_file_location("analyse_mission_cli", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def cli():
    return load_cli()


@pytest.fixture
def db(tmp_path):
    path = str(tmp_path / "aegis.db")
    vi = build_video_intelligence(database_path=path)
    vi.load_demo_mission()
    vi.close()
    return path


def run(cli, capsys, *args):
    code = cli.main(list(args))
    out, err = capsys.readouterr()
    return code, out, err


def test_first_run_stores_and_reports_the_evidence_chain(cli, capsys, db):
    code, out, err = run(cli, capsys, "--mission", DEMO_MISSION_ID, "--database", db)
    assert code == 0 and err == ""
    assert f"Mission {DEMO_MISSION_ID}: analysed and stored." in out
    assert "Frames: 24 analysed (2 partially evaluated, 0 not evaluated)" in out
    assert "PARTIAL: No telemetry within the correlation tolerance" in out
    assert "Rule hits: 5" in out and "Incidents: 3" in out
    assert "AEGIS-DEMO-001-I002 [CRITICAL]" in out and "AEGIS-DEMO-001-F043201-H01" in out
    out.encode("ascii")                             # printable on any Windows console code page


def test_second_run_writes_nothing(cli, capsys, db):
    run(cli, capsys, "--mission", DEMO_MISSION_ID, "--database", db)
    code, out, _ = run(cli, capsys, "--mission", DEMO_MISSION_ID, "--database", db)
    assert code == 0 and "already analysed with the same settings and evidence; nothing written" in out


def test_a_mission_with_no_frames_is_reported_with_a_warning(cli, capsys, db):
    vi = build_video_intelligence(database_path=db)
    start = datetime(2026, 12, 9, 1, 0)
    vi.ingestion.create_mission(VideoMission(mission_id="MSN-EMPTY", mission_name="Aborted",
                                             source_id="cam-1", drone_id="d1", property_id="p1"))
    vi.ingestion.start_mission("MSN-EMPTY", start)
    vi.ingestion.complete_mission("MSN-EMPTY", start + timedelta(minutes=1))
    vi.ingestion.correlate_mission("MSN-EMPTY", timedelta(seconds=10))
    vi.close()
    code, out, _ = run(cli, capsys, "--mission", "MSN-EMPTY", "--database", db)
    assert code == 0 and "WARNING: the mission has no frames" in out and "Incidents: 0" in out


def test_refusals_exit_with_1_and_say_why(cli, capsys, db):
    code, out, err = run(cli, capsys, "--mission", "NO-SUCH-MISSION", "--database", db)
    assert (code, out) == (1, "") and "Not analysed: Mission NO-SUCH-MISSION does not exist." in err


def test_a_missing_database_file_is_not_created(cli, capsys, tmp_path):
    missing = tmp_path / "nowhere.db"
    code, _, err = run(cli, capsys, "--mission", DEMO_MISSION_ID, "--database", str(missing))
    assert code == 1 and "No database file was found" in err and not missing.exists()
    assert str(tmp_path) not in err                  # no filesystem paths in messages


def test_an_in_memory_database_is_a_usage_error(cli, capsys):
    code, _, err = run(cli, capsys, "--mission", DEMO_MISSION_ID, "--database", ":memory:")
    assert code == 2 and "Give a database file" in err
