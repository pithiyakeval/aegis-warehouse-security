import pytest


@pytest.fixture(autouse=True)
def isolate_dashboard_database(monkeypatch, tmp_path):
    """Give every dashboard test its own isolated SQLite database."""
    database_path = tmp_path / "aegis-dashboard-test.db"
    monkeypatch.setenv("AEGIS_DATABASE_PATH", str(database_path))
    # No test reaches a real language model: the AI analyst reports NOT CONFIGURED unless a test
    # injects a scripted model into the session.
    monkeypatch.setenv("AEGIS_LLM_PROVIDER", "none")
