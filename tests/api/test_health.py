"""Health: liveness, readiness, degraded start-up, and no leaked configuration."""
from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import aegis
from aegis.core.config import Settings
from aegis.core.exceptions import ConfigurationError
from aegis.interfaces.api.app import create_app

API = "/api/v1"


def test_readiness_reports_an_available_persistent_database(client: TestClient) -> None:
    r = client.get(f"{API}/health")
    assert r.status_code == 200
    assert r.json() == {"name": "AEGIS API", "api_version": "1.0.0", "app_version": aegis.__version__,
                        "status": "ok", "database": {"status": "available", "persistent": True}}


def test_liveness_is_always_ok(client: TestClient) -> None:
    r = client.get(f"{API}/health/live")
    assert (r.status_code, r.json()) == (200, {"status": "alive"})


def test_health_never_exposes_the_database_path(client: TestClient, demo_db: str) -> None:
    text = client.get(f"{API}/health").text
    assert demo_db not in text and Path(demo_db).name not in text and "aegis-api-test" not in text


def test_in_memory_database_is_reported_as_not_persistent() -> None:
    with TestClient(create_app(Settings())) as c:
        r = c.get(f"{API}/health")
    assert r.status_code == 200 and r.json()["database"] == {"status": "available", "persistent": False}


def _newer_schema_database(path: str) -> None:
    with closing(sqlite3.connect(path)) as conn:
        conn.execute("PRAGMA user_version = 99")
        conn.commit()


def test_an_unopenable_database_starts_degraded_and_reports_503(db_path: str) -> None:
    _newer_schema_database(db_path)
    with TestClient(create_app(Settings(database_path=db_path))) as c:
        health = c.get(f"{API}/health")
        live = c.get(f"{API}/health/live")
        data = c.get(f"{API}/missions")
    assert health.status_code == 503
    assert health.json()["status"] == "unavailable"
    assert health.json()["database"] == {"status": "unavailable", "persistent": None}
    assert live.status_code == 200                                     # the process itself is fine
    assert data.status_code == 503 and data.headers["Retry-After"] == "5"
    assert data.json()["error"]["code"] == "DATABASE_UNAVAILABLE"
    assert db_path not in data.text and "99" not in data.json()["error"]["message"]
    with closing(sqlite3.connect(db_path)) as conn:                    # the file was left untouched
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 99


def test_readiness_fails_when_the_database_stops_answering(demo_db: str) -> None:
    app = create_app(Settings(database_path=demo_db))
    with TestClient(app) as c:
        assert c.get(f"{API}/health").status_code == 200
        app.state.store.close()                                         # simulate a lost connection
        r = c.get(f"{API}/health")
    assert r.status_code == 503 and r.json()["database"]["status"] == "unavailable"


def test_production_refuses_an_in_memory_database() -> None:
    with pytest.raises(ConfigurationError, match="AEGIS_DATABASE_PATH"):
        create_app(Settings(environment="production"))


def test_production_with_a_file_database_starts(demo_db: str) -> None:
    with TestClient(create_app(Settings(environment="production", database_path=demo_db))) as c:
        assert c.get(f"{API}/health").status_code == 200
