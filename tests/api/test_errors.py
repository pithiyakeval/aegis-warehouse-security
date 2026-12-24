"""Error envelope, request IDs, no information leaks, CORS.

Failures that cannot be produced through the public API (an unexpected bug, a busy
database) are simulated by overriding ONE dependency with a stand-in that raises;
everything else is the real application.
"""
from __future__ import annotations

from collections.abc import Iterator
from typing import NoReturn

import pytest
from fastapi.testclient import TestClient

from aegis.core.config import Settings
from aegis.core.exceptions import DatabaseUnavailableError, DataIntegrityError
from aegis.interfaces.api.app import create_app
from aegis.interfaces.api.dependencies import get_queries

API = "/api/v1"
DEMO = "AEGIS-DEMO-001"
SECRET_DETAIL = r"SELECT * FROM missions WHERE path='C:\secret\aegis.db' token=sk-test-123"


class _Failing:
    """Stands in for MissionQueries and raises on any call."""

    def __init__(self, exc: Exception) -> None:
        self._exc = exc

    def __getattr__(self, name: str) -> object:
        def fail(*_args: object, **_kwargs: object) -> NoReturn:
            raise self._exc
        return fail


@pytest.fixture
def failing(demo_db: str) -> Iterator[tuple[TestClient, dict[str, object]]]:
    app = create_app(Settings(database_path=demo_db))
    holder: dict[str, object] = {}
    app.dependency_overrides[get_queries] = lambda: _Failing(holder["exc"])     # type: ignore[arg-type]
    with TestClient(app, raise_server_exceptions=False) as c:
        yield c, holder


def assert_envelope(body: dict[str, object]) -> dict[str, object]:
    assert set(body) == {"error"}
    error = body["error"]
    assert isinstance(error, dict) and set(error) == {"code", "message", "details"}
    assert isinstance(error["code"], str) and error["code"].isupper()
    return error


@pytest.mark.parametrize(("method", "url", "status"), [
    ("GET", f"{API}/missions/NOPE-1", 404),
    ("GET", f"{API}/frames/{DEMO}-F999999", 404),
    ("GET", f"{API}/missions/bad id", 422),
    ("GET", f"{API}/missions?page=0", 422),
    ("POST", f"{API}/missions/{DEMO}/start", 422),                     # missing body
    ("GET", f"{API}/no-such-route", 404),
    ("PUT", f"{API}/missions/{DEMO}", 405),
])
def test_every_error_uses_the_envelope_and_carries_a_request_id(client: TestClient, method: str, url: str,
                                                                 status: int) -> None:
    r = client.request(method, url)
    assert r.status_code == status
    assert_envelope(r.json())
    assert len(r.headers["X-Request-ID"]) == 32


def test_successful_responses_carry_unique_request_ids(client: TestClient) -> None:
    ids = {client.get(f"{API}/health/live").headers["X-Request-ID"] for _ in range(5)}
    assert len(ids) == 5


def test_validation_errors_do_not_echo_input(client: TestClient) -> None:
    payload = "<script>alert(1)</script>"
    r = client.post(f"{API}/missions", json={"mission_id": payload, "mission_name": payload})
    assert r.status_code == 422 and payload not in r.text and "alert" not in r.text


def test_an_unexpected_error_is_500_with_only_a_request_id(failing: tuple[TestClient, dict[str, object]],
                                                          caplog: pytest.LogCaptureFixture) -> None:
    c, holder = failing
    holder["exc"] = RuntimeError(SECRET_DETAIL)
    r = c.get(f"{API}/missions/{DEMO}")
    assert r.status_code == 500
    error = assert_envelope(r.json())
    assert error == {"code": "INTERNAL_ERROR", "message": "An unexpected error occurred.",
                     "details": {"request_id": r.headers["X-Request-ID"]}}
    for leak in ("SELECT", "secret", "aegis.db", "sk-test", "Traceback", "RuntimeError"):
        assert leak not in r.text
    assert SECRET_DETAIL not in caplog.text
    assert any(rec.levelname == "ERROR" and getattr(rec, "request_id", None) == r.headers["X-Request-ID"]
               for rec in caplog.records)                           # the operator can find it in the log


def test_a_busy_database_is_503_with_a_generic_message(failing: tuple[TestClient, dict[str, object]]) -> None:
    c, holder = failing
    holder["exc"] = DatabaseUnavailableError(SECRET_DETAIL)
    r = c.get(f"{API}/missions")
    assert r.status_code == 503 and r.headers["Retry-After"] == "5"
    assert assert_envelope(r.json()) == {"code": "DATABASE_UNAVAILABLE", "details": None,
                                         "message": "The database is unavailable or busy. Try again shortly."}
    assert "secret" not in r.text and "SELECT" not in r.text


def test_a_data_integrity_failure_is_reported_as_such(failing: tuple[TestClient, dict[str, object]]) -> None:
    c, holder = failing
    holder["exc"] = DataIntegrityError("Stored frame AEGIS-DEMO-001-F000001 is unreadable.")
    r = c.get(f"{API}/missions/{DEMO}/frames")
    assert r.status_code == 500
    assert assert_envelope(r.json())["code"] == "DATA_INTEGRITY_ERROR"


def test_openapi_and_docs_do_not_leak_configuration(client: TestClient, demo_db: str) -> None:
    for url in ("/openapi.json", "/docs", "/redoc"):
        text = client.get(url).text
        assert demo_db not in text and "aegis-api-test" not in text


# ---------------------------------------------------------------- CORS
def test_no_cors_headers_by_default(client: TestClient) -> None:
    r = client.get(f"{API}/health", headers={"Origin": "http://evil.example"})
    assert "access-control-allow-origin" not in r.headers


def test_cors_allows_only_configured_origins(demo_db: str) -> None:
    settings = Settings(database_path=demo_db, api_cors_origins=("http://localhost:3000",))
    with TestClient(create_app(settings)) as c:
        ok = c.get(f"{API}/health", headers={"Origin": "http://localhost:3000"})
        other = c.get(f"{API}/health", headers={"Origin": "http://evil.example"})
        preflight = c.options(f"{API}/missions", headers={"Origin": "http://localhost:3000",
                                                          "Access-Control-Request-Method": "DELETE"})
    assert ok.headers["access-control-allow-origin"] == "http://localhost:3000"
    assert "access-control-allow-credentials" not in ok.headers
    assert "access-control-allow-origin" not in other.headers
    assert preflight.status_code == 400                                 # only GET and POST are allowed
