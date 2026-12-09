"""Production wiring over Turso: configuration, the shared adapter, the repositories end to end,
and the production start-up path. The Turso server is the local stand-in from conftest.py."""
import sqlite3
from contextlib import closing

import pytest
from fastapi.testclient import TestClient
from streamlit.testing.v1 import AppTest

from aegis.bootstrap import container
from aegis.bootstrap.container import (
    DEMO_MISSION_ID,
    build_demo_pipeline,
    build_evidence_service,
    build_incident_reviews,
    build_mission_analysis,
    build_pipeline,
    build_video_intelligence,
    schema_version_of,
)
from aegis.core.config import Settings
from aegis.core.exceptions import ConfigurationError, DatabaseUnavailableError
from aegis.domain.incidents.review import ReviewStatus
from aegis.infrastructure.database.sqlite.database import SQLiteDatabase
from aegis.infrastructure.database.sqlite.schema import LATEST_VERSION
from aegis.infrastructure.database.turso.database import TursoDatabase
from aegis.interfaces.api.app import create_app

pytest.importorskip("turso_serverless")

URL = "libsql://aegis-test.example.turso.io"        # the stand-in server checks these (conftest.py)
TOKEN = "test-token-not-a-secret"
API = "/api/v1"
TURSO_ENV = {"TURSO_DATABASE_URL": URL, "TURSO_AUTH_TOKEN": TOKEN}


@pytest.fixture
def settings(turso):
    return Settings.from_env(TURSO_ENV)


@pytest.fixture(autouse=True)
def no_shared_connections_leak():
    yield
    assert container._SHARED_TURSO._open == {}, "a test left a shared Turso connection open"


# ---------------------------------------------------------------- one shared adapter
def test_mission_and_review_stores_share_one_turso_adapter(settings, turso):
    video, reviews = build_video_intelligence(settings), build_incident_reviews(settings)
    try:
        assert isinstance(video._database, TursoDatabase)
        assert reviews._database is video._database
        assert video.database_path == reviews.database_path == "turso://aegis-test.example.turso.io"
        assert video.is_persistent and reviews.is_persistent
        assert len(turso.sessions) == 1                            # one driver connection
    finally:
        video.close()
        reviews.close()


def test_closing_one_store_never_closes_the_connection_the_other_still_uses(settings):
    video, reviews = build_video_intelligence(settings), build_incident_reviews(settings)
    shared = video._database
    video.close()
    video.close()                                                  # a second close releases nothing more
    assert container._SHARED_TURSO.users(shared) == 1
    assert reviews._database.is_available()
    assert reviews.service.status_counts() is not None
    reviews.close()
    assert container._SHARED_TURSO.users(shared) == 0
    assert not shared.is_available()                               # the last user closed it


def test_a_closed_shared_adapter_is_replaced_by_a_new_one_on_the_next_build(settings):
    first = build_video_intelligence(settings)
    old = first._database
    first.close()
    second = build_video_intelligence(settings)
    try:
        assert second._database is not old and second._database.is_available()
    finally:
        second.close()


def test_every_session_of_a_process_shares_the_adapter_and_other_credentials_do_not(settings, turso):
    one, two = build_video_intelligence(settings), build_video_intelligence(settings)
    try:
        assert one._database is two._database
        assert container._SHARED_TURSO.users(one._database) == 2
        assert TOKEN not in repr(container._SHARED_TURSO._open)    # keys are digests, not tokens
    finally:
        one.close()
        two.close()


# ---------------------------------------------------------------- configuration
def test_sqlite_stays_the_default_and_an_explicit_path_always_means_sqlite(settings, tmp_path, turso):
    local = build_video_intelligence(Settings())
    explicit = build_video_intelligence(settings, database_path=str(tmp_path / "local.db"))
    try:
        assert type(local._database) is SQLiteDatabase and not local.is_persistent
        assert type(explicit._database) is SQLiteDatabase
        assert explicit.database_path == str(tmp_path / "local.db")
        assert turso.sessions == []
    finally:
        local.close()
        explicit.close()


def test_sqlite_stores_keep_their_own_connections(tmp_path):
    path = str(tmp_path / "aegis.db")
    video, reviews = build_video_intelligence(database_path=path), build_incident_reviews(database_path=path)
    try:
        assert video._database is not reviews._database
    finally:
        video.close()
        reviews.close()
    with pytest.raises(sqlite3.ProgrammingError):                 # closed, like before
        video._database._connection.execute("SELECT 1")


def test_observation_and_demo_pipelines_never_touch_turso(settings, turso):
    with closing(build_demo_pipeline(settings)) as demo, closing(build_pipeline(settings)) as pipeline:
        assert demo is not pipeline
    assert turso.sessions == []


def _settings_page() -> None:
    import streamlit as st

    from aegis.interfaces.dashboard.state import settings

    s = settings()
    st.text(f"url={s.turso_database_url} token_set={bool(s.turso_auth_token)} persistent={s.is_persistent}")


@pytest.fixture
def no_turso_env(monkeypatch):
    for name in ("TURSO_DATABASE_URL", "TURSO_AUTH_TOKEN", "AEGIS_DATABASE_PATH", "AEGIS_DATABASE_BACKEND"):
        monkeypatch.delenv(name, raising=False)


def test_the_dashboard_reads_turso_credentials_from_streamlit_secrets(no_turso_env):
    app = AppTest.from_function(_settings_page)
    app.secrets["TURSO_DATABASE_URL"] = URL
    app.secrets["TURSO_AUTH_TOKEN"] = TOKEN
    app.run()
    assert not app.exception
    shown = app.text[0].value
    assert shown == f"url={URL} token_set=True persistent=True"
    assert TOKEN not in shown


def test_environment_variables_take_precedence_over_streamlit_secrets(no_turso_env, monkeypatch):
    monkeypatch.setenv("TURSO_DATABASE_URL", "libsql://from-environment.example.turso.io")
    monkeypatch.setenv("TURSO_AUTH_TOKEN", "environment-token")
    app = AppTest.from_function(_settings_page)
    app.secrets["TURSO_DATABASE_URL"] = URL
    app.secrets["TURSO_AUTH_TOKEN"] = TOKEN
    app.run()
    assert app.text[0].value.startswith("url=libsql://from-environment.example.turso.io token_set=True")


def test_without_secrets_or_environment_the_dashboard_uses_local_sqlite_defaults(no_turso_env):
    app = AppTest.from_function(_settings_page)
    app.run()
    assert app.text[0].value == "url=None token_set=False persistent=False"


def test_half_configured_turso_secrets_fail_loudly(no_turso_env):
    app = AppTest.from_function(_settings_page)
    app.secrets["TURSO_DATABASE_URL"] = URL
    app.run()
    assert app.exception and "TURSO_AUTH_TOKEN" in app.exception[0].message
    assert isinstance(ConfigurationError("x"), Exception)


# ---------------------------------------------------------------- the repositories end to end
def _masked_dump(connection: sqlite3.Connection) -> dict[str, list[tuple]]:
    """Every AEGIS table, with system record times (*_at) masked: the two runs ran at other times."""
    out = {}
    tables = [r[0] for r in connection.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' "
        "AND name != '_aegis_metadata' ORDER BY name")]
    for table in tables:
        cur = connection.execute(f"SELECT * FROM {table}")
        timed = [i for i, d in enumerate(cur.description) if d[0].endswith("_at")]
        out[table] = sorted((tuple(None if i in timed else v for i, v in enumerate(row)) for row in cur),
                            key=repr)
    return out


def _run_the_mission_workflow(video, reviews) -> dict[str, object]:
    first = video.load_demo_mission()
    again = video.load_demo_mission()                             # repeatable: nothing new
    video.ingestion.correlate_mission(DEMO_MISSION_ID, video.settings.telemetry_tolerance)
    analysis = build_mission_analysis(video).analyse(DEMO_MISSION_ID)
    evidence = build_evidence_service(video)
    incidents = evidence.list_incidents(DEMO_MISSION_ID).items
    target = incidents[0].incident.incident_id
    reviews.service.change_status(target, ReviewStatus.ACKNOWLEDGED, actor="operator")
    reviews.service.add_note(target, "Checked on camera.", author="operator")
    return {"first_frames": dict(first.frames), "first_telemetry": first.telemetry.inserted,
            "again_telemetry": again.telemetry.inserted,
            "analysis": (analysis.analysis.config_fingerprint, analysis.analysis.evidence_fingerprint),
            "incidents": [i.incident.incident_id for i in incidents],
            "review": reviews.service.review_of(target).status,
            "schema": schema_version_of(video)}


def test_the_repositories_store_and_read_the_same_data_on_turso_as_on_sqlite(settings, turso, tmp_path):
    path = str(tmp_path / "local.db")
    local_video = build_video_intelligence(database_path=path)
    local_reviews = build_incident_reviews(database_path=path)
    remote_video, remote_reviews = build_video_intelligence(settings), build_incident_reviews(settings)
    try:
        local = _run_the_mission_workflow(local_video, local_reviews)
        remote = _run_the_mission_workflow(remote_video, remote_reviews)
    finally:
        for store in (local_video, local_reviews, remote_video, remote_reviews):
            store.close()
    assert remote == local
    assert remote["schema"] == LATEST_VERSION and remote["incidents"]
    with closing(sqlite3.connect(path)) as a, closing(turso.raw()) as b:
        assert _masked_dump(b) == _masked_dump(a)


def test_the_append_only_audit_trail_is_enforced_on_turso(settings, turso):
    video, reviews = build_video_intelligence(settings), build_incident_reviews(settings)
    try:
        _run_the_mission_workflow(video, reviews)
        with pytest.raises(sqlite3.IntegrityError, match="append-only"), video._database.write() as tx:
            tx.execute("DELETE FROM incident_audit")
        assert video._database.scalar("SELECT COUNT(*) FROM incident_audit") >= 2
    finally:
        video.close()
        reviews.close()


# ---------------------------------------------------------------- production start-up
def test_production_api_starts_on_a_new_turso_database_and_provisions_it(turso):
    settings = Settings.from_env({**TURSO_ENV, "AEGIS_ENV": "production"})
    assert settings.is_persistent
    app = create_app(settings)
    with TestClient(app) as client:
        response = client.get(f"{API}/health")
        assert response.status_code == 200, response.text
        assert response.json()["database"]["persistent"] is True
        assert URL not in response.text and TOKEN not in response.text
    with closing(turso.raw()) as raw:
        assert raw.execute("SELECT schema_version FROM _aegis_metadata").fetchone() == (LATEST_VERSION,)


def test_production_api_without_a_persistent_database_is_refused():
    with pytest.raises(ConfigurationError, match="production"):
        create_app(Settings.from_env({"AEGIS_ENV": "production"}))


# ---------------------------------------------------------------- explicit backend selection
def test_an_explicit_sqlite_backend_ignores_turso_credentials(turso, tmp_path):
    path = str(tmp_path / "local.db")
    settings = Settings.from_env({**TURSO_ENV, "AEGIS_DATABASE_BACKEND": "sqlite",
                                  "AEGIS_DATABASE_PATH": path})
    video, reviews = build_video_intelligence(settings), build_incident_reviews(settings)
    try:
        assert type(video._database) is SQLiteDatabase and video.database_path == path
        assert type(reviews._database) is SQLiteDatabase
        assert turso.sessions == []                                # Turso was never contacted
    finally:
        video.close()
        reviews.close()


def test_an_explicit_turso_backend_uses_turso_and_never_falls_back_to_sqlite(turso, tmp_path):
    settings = Settings.from_env({**TURSO_ENV, "AEGIS_DATABASE_BACKEND": "turso",
                                  "AEGIS_DATABASE_PATH": str(tmp_path / "local.db")})
    video = build_video_intelligence(settings)
    try:
        assert isinstance(video._database, TursoDatabase)
    finally:
        video.close()
    turso.fail_next.extend(["SELECT", "SELECT"])                  # unreachable, also on the retry
    with pytest.raises(DatabaseUnavailableError):
        build_video_intelligence(settings)
    assert not (tmp_path / "local.db").exists()                    # no silent local fallback


# ---------------------------------------------------------------- one database for all four services
def test_missions_analysis_evidence_and_reviews_share_one_turso_connection(settings, turso):
    video, reviews = build_video_intelligence(settings), build_incident_reviews(settings)
    try:
        _run_the_mission_workflow(video, reviews)                  # every service reads and writes
        assert len(turso.sessions) == 1                            # ...through ONE driver connection
        assert container._SHARED_TURSO.users(video._database) == 2
    finally:
        video.close()
        reviews.close()
    assert not video._database.is_available()                      # the last user closed it


def test_the_api_lifespan_releases_the_shared_connection_on_shutdown(turso):
    app = create_app(Settings.from_env({**TURSO_ENV, "AEGIS_DATABASE_BACKEND": "turso"}))
    with TestClient(app) as client:
        assert client.get(f"{API}/health").status_code == 200
        shared = app.state.store._database
        assert container._SHARED_TURSO.users(shared) == 1
    assert container._SHARED_TURSO.users(shared) == 0 and not shared.is_available()


def test_production_with_explicit_sqlite_in_memory_is_refused_even_with_turso_credentials():
    settings = Settings.from_env({**TURSO_ENV, "AEGIS_ENV": "production",
                                  "AEGIS_DATABASE_BACKEND": "sqlite"})
    with pytest.raises(ConfigurationError, match="production requires persistent storage"):
        create_app(settings)


def test_the_dashboard_honours_an_explicit_backend_from_streamlit_secrets(no_turso_env):
    def page() -> None:
        import streamlit as st

        from aegis.interfaces.dashboard.state import settings
        st.text(settings().database_backend_name)

    app = AppTest.from_function(page)
    app.secrets["TURSO_DATABASE_URL"] = URL
    app.secrets["TURSO_AUTH_TOKEN"] = TOKEN
    app.secrets["AEGIS_DATABASE_BACKEND"] = "sqlite"
    app.run()
    assert not app.exception and app.text[0].value == "sqlite"


# ---------------------------------------------------------------- concurrent use of the shared adapter
NOTE = "INSERT INTO incident_notes (incident_reference, author, text, created_at) VALUES (?, 'op', ?, 't')"


def test_concurrent_sessions_writing_through_the_shared_adapter_stay_atomic(settings):
    """Dashboard sessions run on separate threads and share one adapter: each transaction must stay
    whole (two rows or none), and no thread may see or commit another thread's open transaction."""
    import threading

    stores = [build_incident_reviews(settings) for _ in range(6)]
    db = stores[0]._database
    errors: list[BaseException] = []

    def session(n: int) -> None:
        try:
            for i in range(5):
                failing = i == 2
                try:
                    with db.write() as tx:
                        tx.execute(NOTE, (f"S{n}", f"{i}-a"))
                        assert db.scalar("SELECT COUNT(*) FROM incident_notes WHERE incident_reference = ? "
                                         "AND text = ?", (f"S{n}", f"{i}-a")) == 1
                        tx.execute(NOTE, (f"S{n}", f"{i}-b"))
                        if failing:
                            raise RuntimeError("rolled back on purpose")
                except RuntimeError:
                    pass
        except BaseException as exc:          # reported below; a thread must not swallow failures
            errors.append(exc)

    threads = [threading.Thread(target=session, args=(n,)) for n in range(6)]
    try:
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=60)
        assert not errors, errors
        assert all(not t.is_alive() for t in threads)
        assert all(store._database is db for store in stores)
        rows = db.query("SELECT incident_reference, text FROM incident_notes")
        assert len(rows) == 6 * 4 * 2                              # 4 committed writes of 2 rows each
        assert not any(str(r[1]).startswith("2-") for r in rows)   # the failed write left nothing
    finally:
        for store in stores:
            store.close()
