import os

import pytest

TURSO_VARIABLES = ("TURSO_DATABASE_URL", "TURSO_AUTH_TOKEN")


@pytest.fixture(autouse=True)
def isolate_dashboard_database(monkeypatch, tmp_path):
    """Give every dashboard test its own isolated SQLite database, and never a hosted one.

    Turso credentials are removed from the environment and the resulting settings are checked,
    so no dashboard test can reach a hosted (possibly production) database.
    """
    for name in TURSO_VARIABLES:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("AEGIS_DATABASE_BACKEND", "sqlite")
    database_path = tmp_path / "aegis-dashboard-test.db"
    monkeypatch.setenv("AEGIS_DATABASE_PATH", str(database_path))
    monkeypatch.setenv("AEGIS_LLM_PROVIDER", "none")

    from aegis.core.config import Settings
    settings = Settings.from_env(dict(os.environ))
    assert not settings.uses_turso, "a dashboard test must never use a hosted database"
