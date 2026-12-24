"""The OpenAPI contract and the Postman collection agree with the implemented API."""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from aegis.core.config import Settings
from aegis.interfaces.api.app import create_app

COLLECTION = Path(__file__).resolve().parents[2] / "docs" / "postman" / "AEGIS_API.postman_collection.json"
TAGS = {"Health", "Missions", "Video Frames", "Telemetry", "Analysis", "Incidents", "Evidence", "AI Analyst"}

# The documented endpoint table (docs/API.md). Changing the API means changing this on purpose.
ENDPOINTS = {
    ("GET", "/api/v1/health"), ("GET", "/api/v1/health/live"),
    ("GET", "/api/v1/missions"), ("POST", "/api/v1/missions"),
    ("GET", "/api/v1/missions/{mission_id}"),
    ("POST", "/api/v1/missions/{mission_id}/start"),
    ("POST", "/api/v1/missions/{mission_id}/complete"),
    ("POST", "/api/v1/missions/{mission_id}/fail"),
    ("GET", "/api/v1/missions/{mission_id}/frames"),
    ("GET", "/api/v1/missions/{mission_id}/frames/search"),
    ("GET", "/api/v1/frames/{frame_id}"),
    ("GET", "/api/v1/missions/{mission_id}/telemetry"),
    ("GET", "/api/v1/missions/{mission_id}/timeline"),
    ("GET", "/api/v1/missions/{mission_id}/correlations"),
    ("POST", "/api/v1/missions/{mission_id}/correlate"),
    # Phase 1.7: stored analysis and evidence (the POST exists only on a loopback-bound API)
    ("GET", "/api/v1/missions/{mission_id}/analysis"),
    ("POST", "/api/v1/missions/{mission_id}/analysis"),
    ("GET", "/api/v1/missions/{mission_id}/incidents"),
    # 2026-12-15 (approved, additive, read-only): every mission's incidents in one batched read
    ("GET", "/api/v1/incidents"),
    ("GET", "/api/v1/incidents/{incident_id}"),
    ("GET", "/api/v1/incidents/{incident_id}/review"),
    ("GET", "/api/v1/missions/{mission_id}/events"),
    ("GET", "/api/v1/frames/{frame_id}/evidence"),
    ("GET", "/api/v1/evidence/{evidence_id}"),
    # 2026-12-16 (approved, additive, read-only): the evidence registry
    ("GET", "/api/v1/evidence"),
    # 2026-12-16 (additive, read-only, G3): configuration and component status for System Operations
    ("GET", "/api/v1/system/status"),
    # The AI analyst (operator key; without authentication only on a loopback-bound API)
    ("GET", "/api/v1/analyst/status"),
    ("POST", "/api/v1/missions/{mission_id}/analyst/questions"),
    # Hardening 2026-12-10: write the answer of an interrupted investigation without re-running tools
    ("POST", "/api/v1/missions/{mission_id}/analyst/investigations/{investigation_id}/resume"),
}


@pytest.fixture(scope="module")
def spec() -> dict[str, Any]:
    return create_app(Settings()).openapi()


def operations(spec: dict[str, Any]) -> list[tuple[str, str, dict[str, Any]]]:
    return [(method.upper(), path, op) for path, item in spec["paths"].items() for method, op in item.items()]


def test_spec_is_served_with_docs() -> None:
    with TestClient(create_app(Settings())) as c:
        r = c.get("/openapi.json")
        assert r.status_code == 200 and r.json()["info"]["title"] == "AEGIS API"
        assert c.get("/docs").status_code == 200 and c.get("/redoc").status_code == 200


def test_exactly_the_documented_endpoints_exist(spec: dict[str, Any]) -> None:
    assert {(m, p) for m, p, _ in operations(spec)} == ENDPOINTS


def test_no_destructive_or_update_methods(spec: dict[str, Any]) -> None:
    assert not [p for m, p, _ in operations(spec) if m in {"DELETE", "PUT", "PATCH"}]


def test_every_operation_is_tagged_and_summarised(spec: dict[str, Any]) -> None:
    assert {t["name"] for t in spec["tags"]} == TAGS
    for method, path, op in operations(spec):
        assert len(op["tags"]) == 1 and op["tags"][0] in TAGS, (method, path)
        assert op.get("summary") and op.get("description"), (method, path)


def test_documented_errors_use_the_envelope(spec: dict[str, Any]) -> None:
    for method, path, op in operations(spec):
        for status, response in op["responses"].items():
            if status.startswith(("4", "5")) and not path.endswith("/health"):
                ref = response["content"]["application/json"]["schema"]["$ref"]
                assert ref == "#/components/schemas/ErrorResponse", (method, path, status)
    assert "HTTPValidationError" not in spec["components"]["schemas"]       # FastAPI's default shape


def test_operations_that_take_input_document_422(spec: dict[str, Any]) -> None:
    for method, path, op in operations(spec):
        if op.get("parameters") or op.get("requestBody"):
            assert "422" in op["responses"], (method, path)


def test_authentication_is_described_as_implemented(spec: dict[str, Any]) -> None:
    """Hardening 2026-12-10: API-key authentication now exists (``AEGIS_API_KEY``), optional for a
    loopback-bound development API. The description must say exactly that: no OpenAPI security
    requirement is declared globally (health stays public), and nothing more is claimed."""
    assert "security" not in spec
    description = spec["info"]["description"]
    for claim in ("AEGIS_API_KEY", "Authorization: Bearer", "AEGIS_API_READ_KEY", "429 RATE_LIMITED",
                  "single-tenant", "/health"):
        assert claim in description, claim
    assert "oauth" not in description.lower() and "login" not in description.lower()


def test_event_times_are_documented_as_site_local(spec: dict[str, Any]) -> None:
    schemas = spec["components"]["schemas"]
    for name, field in [("FrameResponse", "timestamp"), ("TelemetryResponse", "timestamp"),
                        ("MissionResponse", "started_at"), ("MissionResponse", "ended_at"),
                        ("MissionStart", "started_at")]:
        assert "WITHOUT a UTC offset" in schemas[name]["properties"][field]["description"], (name, field)
    assert "UTC" in schemas["CorrelationResponse"]["properties"]["correlated_at"]["description"]


def test_search_is_not_described_as_object_detection(spec: dict[str, Any]) -> None:
    op = spec["paths"]["/api/v1/missions/{mission_id}/frames/search"]["get"]
    q = next(p for p in op["parameters"] if p["name"] == "q")
    assert "NOT object detection" in q["description"]


# ---------------------------------------------------------------- Postman collection
def _requests(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    for item in items:
        found.extend(_requests(item["item"]) if "item" in item else [item])
    return found


@pytest.fixture(scope="module")
def collection() -> dict[str, Any]:
    with COLLECTION.open(encoding="utf-8") as f:
        data: dict[str, Any] = json.load(f)
    return data


def _template(path: str) -> re.Pattern[str]:
    return re.compile("^" + re.sub(r"\\\{[a-z_]+\\\}", "[^/]+", re.escape(path)) + "$")


def test_collection_metadata(collection: dict[str, Any]) -> None:
    assert collection["info"]["name"] == "AEGIS API v1"
    assert collection["info"]["schema"].endswith("/v2.1.0/collection.json")
    variables = {v["key"]: v["value"] for v in collection["variable"]}
    assert variables["base_url"] == "http://127.0.0.1:8000" and variables["mission_id"] == "AEGIS-DEMO-001"
    # Hardening 2026-12-10: API-key authentication exists, so the collection sends the key from a
    # variable. The committed value must stay empty: a key is entered in Postman, never committed.
    assert collection["auth"] == {"type": "bearer",
                                  "bearer": [{"key": "token", "value": "{{api_key}}", "type": "string"}]}
    assert variables["api_key"] == ""


def test_every_collection_request_is_a_real_operation(collection: dict[str, Any],
                                                      spec: dict[str, Any]) -> None:
    templates = [(m, p, _template(p), op) for m, p, op in operations(spec)]
    requests = _requests(collection["item"])
    assert len(requests) >= len(ENDPOINTS)
    covered = set()
    for req in requests:
        r = req["request"]
        assert r["url"]["host"] == ["{{base_url}}"] and r["url"]["raw"].startswith("{{base_url}}/")
        path = "/" + "/".join(r["url"]["path"])
        matches = [(m, p, op) for m, p, rx, op in templates if m == r["method"] and rx.match(path)]
        assert len(matches) == 1, (req["name"], r["method"], path)
        method, template, op = matches[0]
        covered.add((method, template))
        allowed = {p["name"] for p in op.get("parameters", []) if p["in"] == "query"}
        assert {q["key"] for q in r["url"].get("query", [])} <= allowed, req["name"]
        if "body" in r:
            json.loads(re.sub(r"\{\{\w+\}\}", "x", r["body"]["raw"]))      # bodies are valid JSON
    assert covered == ENDPOINTS                                          # every endpoint has an example


def test_collection_scripts_only_read_real_response_fields(collection: dict[str, Any],
                                                           spec: dict[str, Any]) -> None:
    fields = {name for schema in spec["components"]["schemas"].values()
              for name in schema.get("properties", {})} | {"error"}
    js = {"test", "response", "to", "have", "status", "expect", "keys", "eql", "include", "json",
          "collectionVariables", "set", "get", "length", "now"}
    for req in _requests(collection["item"]):
        for event in req.get("event", []):
            script = "\n".join(event["script"]["exec"])
            script = re.sub(r"//.*", "", script)
            used = set(re.findall(r"\.([A-Za-z_]\w*)", script)) - js
            assert used <= fields, (req["name"], used - fields)
