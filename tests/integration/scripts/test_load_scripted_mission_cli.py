"""scripts/load_scripted_mission.py: explicit, repeatable, never in memory."""
import importlib.util
from pathlib import Path

from aegis.bootstrap.container import SCRIPTED_MISSION_ID, build_video_intelligence

SCRIPT = Path(__file__).resolve().parents[3] / "scripts" / "load_scripted_mission.py"


def load_cli():
    spec = importlib.util.spec_from_file_location("load_scripted_mission_cli", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_load_and_analyse_then_repeat_writes_nothing(tmp_path, capsys):
    cli, path = load_cli(), str(tmp_path / "aegis.db")
    assert cli.main(["--database", path, "--analyse"]) == 0
    out = capsys.readouterr().out
    assert "11 inserted" in out and "9 rule hit(s), 5 incident(s), 6 notification(s)" in out
    assert cli.main(["--database", path, "--analyse"]) == 0
    out = capsys.readouterr().out
    assert "0 inserted, 11 already stored" in out and "already analysed; nothing written" in out
    store = build_video_intelligence(database_path=path)
    assert [m.mission_id for m in store.queries.list_missions().items] == [SCRIPTED_MISSION_ID]
    store.close()


def test_an_in_memory_database_is_refused(capsys):
    assert load_cli().main(["--database", ":memory:"]) == 2
    assert "in-memory" in capsys.readouterr().err
