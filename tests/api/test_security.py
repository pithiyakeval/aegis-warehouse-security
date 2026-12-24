"""API security (hardening, 2026-12-10): authentication, authorization, rate limits, CORS,
security headers, the production guard, health that reveals nothing, and database outages."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient

from aegis.core.config import Settings
from aegis.core.exceptions import ConfigurationError, DatabaseUnavailableError
from aegis.interfaces.api.app import create_app

OPERATOR = "op_" + "A1b2C3d4" * 5  # test-only keys (>= 32 characters)
READER = "rd_" + "Z9y8X7w6" * 5
PUBLIC = "0.0.0.0"  # bound like Render: not loopback
REMOTE = ("203.0.113.7", 40000)
MISSIONS = "/api/v1/missions"
NEW_MISSION = {
    "mission_id": "SEC-001",
    "mission_name": "Security test",
    "drone_id": "drone-1",
    "source_id": "cam-1",
    "property_id": "site-test",
}


def auth(key: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {key}"}


def client_for(db: str, client: tuple[str, int] = REMOTE, **settings: Any) -> TestClient:
    defaults: dict[str, Any] = {
        "database_path": db,
        "api_host": PUBLIC,
        "api_key": OPERATOR,
        "api_read_key": READER,
    }
    return TestClient(create_app(Settings(**{**defaults, **settings})), client=client)


@pytest.fixture
def secured(demo_db: str) -> Iterator[TestClient]:
    with client_for(demo_db) as c:
        yield c


# ---------------------------------------------------------------- configuration
@pytest.mark.parametrize(
    ("settings", "message"),
    [
        ({"api_key": "short"}, "at least 32 characters"),
        ({"api_key": "x" * 31 + " "}, "at least 32 characters"),
        ({"api_read_key": READER}, "needs AEGIS_API_KEY"),
        ({"api_key": OPERATOR, "api_read_key": OPERATOR}, "must differ"),
    ],
)
def test_weak_or_inconsistent_keys_are_refused(settings: dict[str, Any], message: str) -> None:
    with pytest.raises(ConfigurationError, match=message):
        Settings(**settings)


def test_keys_come_from_the_environment_and_are_never_shown() -> None:
    s = Settings.from_env(
        {
            "AEGIS_API_KEY": f"  {OPERATOR} ",
            "AEGIS_API_READ_KEY": READER,
            "AEGIS_API_RATE_LIMIT_PER_MINUTE": "30",
            "AEGIS_API_ANALYST_RATE_LIMIT_PER_MINUTE": "2",
        }
    )
    assert (s.api_key, s.api_read_key, s.api_auth_enabled) == (OPERATOR, READER, True)
    assert (s.api_rate_limit_per_minute, s.api_analyst_rate_limit_per_minute) == (30, 2)
    assert OPERATOR not in repr(s) and READER not in repr(s)


def test_production_on_a_public_address_requires_a_key(db_path: str) -> None:
    with pytest.raises(ConfigurationError, match="requires AEGIS_API_KEY"):
        create_app(Settings(environment="production", database_path=db_path, api_host=PUBLIC))
    create_app(Settings(environment="production", database_path=db_path, api_host="127.0.0.1"))
    create_app(Settings(environment="production", database_path=db_path, api_host=PUBLIC, api_key=OPERATOR))


# ---------------------------------------------------------------- authentication
def test_health_stays_public_and_reveals_nothing(secured: TestClient) -> None:
    for path in ("/api/v1/health", "/api/v1/health/live"):
        r = secured.get(path)
        assert r.status_code == 200, path
    body = secured.get("/api/v1/health").json()
    assert set(body) == {"name", "api_version", "app_version", "status", "database"}
    assert set(body["database"]) == {"status", "persistent"}
    text = secured.get("/api/v1/health").text.lower()
    for leak in ("turso", "libsql", "sqlite", ".db", "token", "key", "path"):
        assert leak not in text, leak


@pytest.mark.parametrize(
    "headers",
    [
        {},
        auth("wrong" * 10),
        {"Authorization": OPERATOR},
        {"Authorization": f"Basic {OPERATOR}"},
        {"Authorization": "Bearer "},
        {"X-API-Key": OPERATOR},
    ],
    ids=["none", "wrong key", "no scheme", "basic", "empty bearer", "other header"],
)
def test_requests_without_a_valid_key_are_401(secured: TestClient, headers: dict[str, str]) -> None:
    r = secured.get(MISSIONS, headers=headers)
    assert r.status_code == 401 and r.headers["WWW-Authenticate"] == 'Bearer realm="aegis"'
    assert r.json() == {
        "error": {
            "code": "UNAUTHORIZED",
            "details": None,
            "message": "A valid API key is required (Authorization: Bearer).",
        }
    }
    assert r.headers["X-Request-ID"] and OPERATOR not in r.text


def test_the_operator_key_reads_and_writes(secured: TestClient) -> None:
    assert secured.get(MISSIONS, headers=auth(OPERATOR)).status_code == 200
    assert secured.post(MISSIONS, json=NEW_MISSION, headers=auth(OPERATOR)).status_code == 201


# ---------------------------------------------------------------- authorization
def test_the_read_key_reads_but_never_writes(secured: TestClient) -> None:
    assert secured.get(f"{MISSIONS}/AEGIS-DEMO-001", headers=auth(READER)).status_code == 200
    for path, body in [
        (MISSIONS, NEW_MISSION),
        (f"{MISSIONS}/AEGIS-DEMO-001/correlate", None),
        (f"{MISSIONS}/AEGIS-DEMO-001/analysis", None),
        (f"{MISSIONS}/AEGIS-DEMO-001/analyst/questions", {"question": "x"}),
    ]:
        r = secured.post(path, json=body, headers=auth(READER))
        assert r.status_code == 403 and r.json()["error"]["code"] == "FORBIDDEN", path
    assert (
        secured.get(MISSIONS, headers=auth(OPERATOR)).json()["pagination"]["total_items"] == 1
    )  # nothing written


def test_the_fleet_incident_list_needs_a_key_and_the_read_key_suffices(secured: TestClient) -> None:
    fleet = "/api/v1/incidents"
    assert secured.get(fleet).status_code == 401
    assert secured.get(fleet, headers=auth("wrong" * 10)).status_code == 401
    assert secured.get(fleet, headers=auth(READER)).status_code == 200
    assert secured.post(fleet, headers=auth(OPERATOR)).status_code == 405       # there is no write


def test_the_evidence_registry_needs_a_key_and_the_read_key_suffices(secured: TestClient) -> None:
    registry = "/api/v1/evidence"
    assert secured.get(registry).status_code == 401
    assert secured.get(registry, headers=auth("wrong" * 10)).status_code == 401
    r = secured.get(registry, headers=auth(READER))
    assert r.status_code == 200 and r.headers.get("x-request-id")
    assert secured.post(registry, headers=auth(OPERATOR)).status_code == 405    # there is no write


def test_with_authentication_the_operator_may_analyse_from_another_machine(secured: TestClient) -> None:
    r = secured.post(f"{MISSIONS}/AEGIS-DEMO-001/analysis", headers=auth(OPERATOR))
    assert r.status_code in (200, 201, 409) and r.json().get("error", {}).get("code") != "LOCALHOST_ONLY"


def test_without_a_key_a_public_api_keeps_writes_and_the_analyst_off(demo_db: str) -> None:
    with client_for(demo_db, api_key=None, api_read_key=None) as c:
        assert c.post(f"{MISSIONS}/AEGIS-DEMO-001/analysis").status_code == 405  # route not mounted
        assert c.get("/api/v1/analyst/status").status_code == 404


# ---------------------------------------------------------------- rate limiting
def test_requests_are_rate_limited_per_key(demo_db: str) -> None:
    with client_for(demo_db, api_rate_limit_per_minute=3) as c:
        codes = [c.get(MISSIONS, headers=auth(OPERATOR)).status_code for _ in range(4)]
        assert codes == [200, 200, 200, 429]
        r = c.get(MISSIONS, headers=auth(OPERATOR))
        assert r.json()["error"]["code"] == "RATE_LIMITED" and 1 <= int(r.headers["Retry-After"]) <= 60
        assert c.get(MISSIONS, headers=auth(READER)).status_code == 200  # another key has its own budget
        assert c.get("/api/v1/health").status_code == 200  # health is never limited


def test_analyst_questions_have_their_own_lower_limit(demo_db: str) -> None:
    with client_for(demo_db, api_analyst_rate_limit_per_minute=1) as c:
        ask = f"{MISSIONS}/AEGIS-DEMO-001/analyst/questions"
        first = c.post(ask, json={"question": "   "}, headers=auth(OPERATOR))  # counted, then rejected (422)
        assert first.status_code != 429
        assert c.post(ask, json={"question": "Again?"}, headers=auth(OPERATOR)).status_code == 429
        assert c.get(MISSIONS, headers=auth(OPERATOR)).status_code == 200  # reads are unaffected


def test_repeated_failed_authentication_is_throttled(secured: TestClient) -> None:
    codes = [secured.get(MISSIONS, headers=auth("guess" * 8)).status_code for _ in range(21)]
    assert codes[:20] == [401] * 20 and codes[20] == 429


# ---------------------------------------------------------------- CORS and headers
def test_cors_preflight_and_errors_carry_cors_headers_for_trusted_origins_only(demo_db: str) -> None:
    origin = "https://ops.example.com"
    with client_for(demo_db, api_cors_origins=(origin,)) as c:
        pre = c.options(
            MISSIONS,
            headers={
                "Origin": origin,
                "Access-Control-Request-Method": "GET",
                "Access-Control-Request-Headers": "Authorization",
            },
        )
        assert pre.status_code == 200 and pre.headers["access-control-allow-origin"] == origin
        assert "authorization" in pre.headers["access-control-allow-headers"].lower()
        denied = c.get(MISSIONS, headers={"Origin": origin})
        assert denied.status_code == 401 and denied.headers["access-control-allow-origin"] == origin
        assert "access-control-allow-credentials" not in denied.headers
        other = c.get(MISSIONS, headers={"Origin": "https://evil.example", **auth(OPERATOR)})
        assert "access-control-allow-origin" not in other.headers


def test_security_headers_are_on_every_response(demo_db: str) -> None:
    with client_for(demo_db, environment="production") as c:
        for r in (c.get("/api/v1/health"), c.get(MISSIONS), c.get(MISSIONS, headers=auth(OPERATOR))):
            assert r.headers["X-Content-Type-Options"] == "nosniff" and r.headers["X-Frame-Options"] == "DENY"
            assert r.headers["Content-Security-Policy"] == "default-src 'none'; frame-ancestors 'none'"
            assert r.headers["Cache-Control"] == "no-store" and r.headers["Referrer-Policy"] == "no-referrer"
            assert r.headers["Strict-Transport-Security"].startswith("max-age=")
        docs = c.get("/docs")
        assert docs.status_code == 200 and "Content-Security-Policy" not in docs.headers  # Swagger UI assets
    with client_for(demo_db) as dev:
        assert (
            "Strict-Transport-Security" not in dev.get("/api/v1/health").headers
        )  # HTTPS only in production


# ---------------------------------------------------------------- database outage and recovery
def test_a_database_outage_is_503_without_details_and_recovers(
    secured: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = secured.app.state.store  # type: ignore[attr-defined]
    monkeypatch.setattr(store, "check_database", lambda: False)
    assert secured.get("/api/v1/health").status_code == 503

    def down(*args: Any, **kwargs: Any) -> Any:
        raise DatabaseUnavailableError("database is locked: SELECT * FROM missions at turso://host-x")

    monkeypatch.setattr(store.queries, "list_missions", down)
    r = secured.get(MISSIONS, headers=auth(OPERATOR))
    assert r.status_code == 503 and r.json()["error"]["code"] == "DATABASE_UNAVAILABLE"
    assert "SELECT" not in r.text and "host-x" not in r.text and r.headers["Retry-After"] == "5"
    monkeypatch.undo()  # the database answers again: the same process recovers without a restart
    assert secured.get("/api/v1/health").status_code == 200
    assert secured.get(MISSIONS, headers=auth(OPERATOR)).status_code == 200
