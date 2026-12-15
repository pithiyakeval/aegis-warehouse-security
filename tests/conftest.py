"""Shared fixtures: a realistic stored fleet in a local SQLite file (never a remote database)."""
import importlib.util
import io
import shutil
from contextlib import redirect_stdout
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
DEMO = "AEGIS-DEMO-001"


@pytest.fixture(scope="session")
def fleet_template(tmp_path_factory) -> Path:
    """The analysed demo mission plus the 12 synthetic missions, built once per test session.

    Copy it (``fleet_database``) before use: tests must not share writes.
    """
    from aegis.bootstrap.container import build_mission_analysis, build_video_intelligence
    from aegis.core.config import Settings

    path = tmp_path_factory.mktemp("fleet") / "fleet.db"
    store = build_video_intelligence(Settings(), database_path=str(path))
    store.load_demo_mission()
    build_mission_analysis(store).analyse(DEMO)
    store.close()
    spec = importlib.util.spec_from_file_location("seed_synthetic_missions",
                                                  REPO / "scripts" / "seed_synthetic_missions.py")
    assert spec is not None and spec.loader is not None
    seed = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(seed)
    with redirect_stdout(io.StringIO()):
        assert seed.main(["--apply", "--database", str(path)], settings=Settings()) == 0
    return path


@pytest.fixture
def fleet_database(fleet_template, tmp_path) -> Path:
    """A private copy of the seeded fleet for one test."""
    target = tmp_path / "fleet.db"
    shutil.copyfile(fleet_template, target)
    return target
