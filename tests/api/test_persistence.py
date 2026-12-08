"""Reliability: the configured file is used, data survives restarts, and the API and the
dashboard's wiring (``build_video_intelligence``) share one database."""
from __future__ import annotations

import sqlite3
from contextlib import closing
from datetime import datetime
from pathlib import Path

from fastapi.testclient import TestClient

from aegis.bootstrap.container import build_video_intelligence
from aegis.core.config import Settings
from aegis.interfaces.api.app import create_app

API = "/api/v1"
DEMO = "AEGIS-DEMO-001"
MISSION = {"mission_id": "MSN-1", "mission_name": "Persistence test", "source_id": "cam-1",
           "drone_id": "drone-1", "property_id": "site-1"}


def missions_in_file(path: str) -> list[str]:
    with closing(sqlite3.connect(path)) as conn:
        return [r[0] for r in conn.execute("SELECT mission_id FROM missions ORDER BY mission_id")]


def test_the_configured_database_file_is_used(db_path: str) -> None:
    assert not Path(db_path).exists()
    with TestClient(create_app(Settings(database_path=db_path))) as c:
        assert c.post(f"{API}/missions", json=MISSION).status_code == 201
    assert missions_in_file(db_path) == ["MSN-1"]


def test_data_survives_an_api_restart(db_path: str) -> None:
    with TestClient(create_app(Settings(database_path=db_path))) as c:
        c.post(f"{API}/missions", json=MISSION)
        c.post(f"{API}/missions/MSN-1/start", json={"started_at": "2026-12-09T01:00:00"})
    with TestClient(create_app(Settings(database_path=db_path))) as c:
        m = c.get(f"{API}/missions/MSN-1").json()
    assert (m["status"], m["started_at"]) == ("PROCESSING", "2026-12-09T01:00:00")


def test_restarting_on_an_existing_database_keeps_everything(demo_db: str) -> None:
    for _ in range(2):
        with TestClient(create_app(Settings(database_path=demo_db))) as c:
            m = c.get(f"{API}/missions/{DEMO}").json()
            assert (m["frame_count"], m["telemetry_count"]) == (24, 45)


def test_api_writes_are_visible_to_the_dashboard_wiring(demo_db: str) -> None:
    """The dashboard builds its services with build_video_intelligence(settings) on the same file."""
    with TestClient(create_app(Settings(database_path=demo_db))) as c:
        assert c.post(f"{API}/missions", json=MISSION).status_code == 201
        dashboard = build_video_intelligence(Settings(database_path=demo_db))   # second connection, same file
        try:
            ids = sorted(m.mission_id for m in dashboard.queries.list_missions().items)
            assert ids == [DEMO, "MSN-1"]
            dashboard.ingestion.start_mission("MSN-1", datetime(2026, 12, 9, 1))
        finally:
            dashboard.close()
        assert c.get(f"{API}/missions/MSN-1").json()["status"] == "PROCESSING"     # and the other way round


def test_a_rejected_conflict_never_overwrites_stored_data(demo_db: str) -> None:
    before = missions_in_file(demo_db)
    with TestClient(create_app(Settings(database_path=demo_db))) as c:
        r = c.post(f"{API}/missions", json={**MISSION, "mission_id": DEMO})
        assert r.status_code == 409
        m = c.get(f"{API}/missions/{DEMO}").json()
    assert m["mission_name"] == "Night perimeter patrol (simulated)" and m["simulated"] is True
    assert missions_in_file(demo_db) == before
