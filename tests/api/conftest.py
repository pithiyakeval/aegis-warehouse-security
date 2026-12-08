"""Fixtures for API integration tests.

Every test gets its own temporary SQLite FILE (never ``data/aegis.db``) and a real
app built by ``create_app``: real lifespan, real application services, real
repositories. Nothing in the application is mocked.
"""
from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from aegis.bootstrap.container import build_video_intelligence
from aegis.core.config import Settings
from aegis.interfaces.api.app import create_app


def load_demo(database_path: str) -> None:
    store = build_video_intelligence(Settings(database_path=database_path))
    try:
        store.load_demo_mission()
    finally:
        store.close()


@pytest.fixture
def db_path(tmp_path: Path) -> str:
    return str(tmp_path / "aegis-api-test.db")


@pytest.fixture
def demo_db(db_path: str) -> str:
    load_demo(db_path)
    return db_path


@pytest.fixture
def client(demo_db: str) -> Iterator[TestClient]:
    """API over a file database holding the simulated demo mission."""
    with TestClient(create_app(Settings(database_path=demo_db))) as c:
        yield c


@pytest.fixture
def empty_client(db_path: str) -> Iterator[TestClient]:
    """API over a new, empty file database."""
    with TestClient(create_app(Settings(database_path=db_path))) as c:
        yield c
