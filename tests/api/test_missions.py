"""Mission endpoints: list, read, create (idempotent), lifecycle, validation."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

API = "/api/v1"
DEMO = "AEGIS-DEMO-001"


def new_mission(mission_id: str, **overrides: object) -> dict[str, object]:
    body: dict[str, object] = {"mission_id": mission_id, "mission_name": "API test mission",
                               "source_id": "cam-test", "drone_id": "drone-test", "property_id": "site-test"}
    body.update(overrides)
    return body


def started(c: TestClient, mission_id: str, at: str = "2026-12-09T01:00:00") -> None:
    assert c.post(f"{API}/missions", json=new_mission(mission_id)).status_code == 201
    assert c.post(f"{API}/missions/{mission_id}/start", json={"started_at": at}).status_code == 200


# ---------------------------------------------------------------- read
def test_list_contains_only_the_demo_mission(client: TestClient) -> None:
    r = client.get(f"{API}/missions")
    assert r.status_code == 200
    body = r.json()
    assert [m["mission_id"] for m in body["items"]] == [DEMO]
    assert body["pagination"] == {"page": 1, "page_size": 20, "total_items": 1, "total_pages": 1}


def test_empty_database_lists_nothing(empty_client: TestClient) -> None:
    body = empty_client.get(f"{API}/missions").json()
    assert body == {"items": [], "pagination": {"page": 1, "page_size": 20, "total_items": 0,
                                                "total_pages": 0}}


def test_demo_mission_detail(client: TestClient) -> None:
    m = client.get(f"{API}/missions/{DEMO}").json()
    assert m["simulated"] is True and m["status"] == "COMPLETED"
    assert (m["started_at"], m["ended_at"]) == ("2026-12-08T00:30:00", "2026-12-08T00:54:30")
    assert m["duration_seconds"] == 1470.0
    assert (m["frame_count"], m["telemetry_count"]) == (24, 45)
    assert m["correlation"] == {"exact": 13, "approximate": 9, "missing": 2, "correlated_frames": 24,
                                "up_to_date": True}
    assert m["metadata"]["data_origin"] == "simulated"


def test_unknown_mission_is_404(client: TestClient) -> None:
    r = client.get(f"{API}/missions/NOPE-1")
    assert r.status_code == 404
    assert r.json() == {"error": {"code": "MISSION_NOT_FOUND", "message": "Mission NOPE-1 does not exist.",
                                  "details": None}}


@pytest.mark.parametrize("bad", ["has space", "x" * 65, "-leading-dash", "semi;colon", "quote'd"])
def test_invalid_mission_ids_are_rejected_before_any_lookup(client: TestClient, bad: str) -> None:
    r = client.get(f"{API}/missions/{bad}")
    assert r.status_code == 422 and r.json()["error"]["code"] == "VALIDATION_ERROR"
    assert bad not in r.text                                           # input is never echoed


# ---------------------------------------------------------------- create
def test_create_returns_201_location_and_the_stored_mission(empty_client: TestClient) -> None:
    r = empty_client.post(f"{API}/missions", json=new_mission("MSN-1", metadata={"operator": "night shift"}))
    assert r.status_code == 201
    assert r.headers["Location"] == f"{API}/missions/MSN-1"
    m = r.json()
    assert (m["mission_id"], m["status"], m["simulated"], m["frame_count"]) == ("MSN-1", "CREATED", False, 0)
    assert m["started_at"] is None and m["metadata"] == {"operator": "night shift"}
    assert empty_client.get(f"{API}/missions/MSN-1").json() == m


def test_identical_create_is_a_safe_retry(empty_client: TestClient) -> None:
    first = empty_client.post(f"{API}/missions", json=new_mission("MSN-1"))
    again = empty_client.post(f"{API}/missions", json=new_mission("MSN-1"))
    assert (first.status_code, again.status_code) == (201, 200)
    assert again.json() == first.json()
    assert empty_client.get(f"{API}/missions").json()["pagination"]["total_items"] == 1


def test_conflicting_create_is_rejected_and_changes_nothing(empty_client: TestClient) -> None:
    empty_client.post(f"{API}/missions", json=new_mission("MSN-1"))
    r = empty_client.post(f"{API}/missions", json=new_mission("MSN-1", mission_name="Something else"))
    assert r.status_code == 409 and r.json()["error"]["code"] == "CONFLICTING_RECORD"
    assert empty_client.get(f"{API}/missions/MSN-1").json()["mission_name"] == "API test mission"


def test_the_demo_mission_id_cannot_be_reused(client: TestClient) -> None:
    r = client.post(f"{API}/missions", json=new_mission(DEMO))
    assert r.status_code == 409 and r.json()["error"]["code"] == "CONFLICTING_RECORD"
    assert client.get(f"{API}/missions/{DEMO}").json()["frame_count"] == 24


@pytest.mark.parametrize(("change", "field"), [
    ({"simulated": True}, "body.simulated"),                           # only the demo loader sets this
    ({"status": "COMPLETED"}, "body.status"),                          # lifecycle goes through actions
    ({"mission_id": "bad id"}, "body.mission_id"),
    ({"mission_name": ""}, "body.mission_name"),
    ({"drone_id": "x" * 65}, "body.drone_id"),
])
def test_invalid_create_bodies_are_rejected(empty_client: TestClient, change: dict[str, object],
                                            field: str) -> None:
    r = empty_client.post(f"{API}/missions", json={**new_mission("MSN-1"), **change})
    assert r.status_code == 422
    err = r.json()["error"]
    assert err["code"] == "VALIDATION_ERROR" and field in [d["field"] for d in err["details"]]
    assert empty_client.get(f"{API}/missions").json()["pagination"]["total_items"] == 0


def test_missing_body_fields_are_listed(empty_client: TestClient) -> None:
    r = empty_client.post(f"{API}/missions", json={"mission_id": "MSN-1"})
    fields = {d["field"] for d in r.json()["error"]["details"]}
    assert r.status_code == 422
    assert fields == {"body.mission_name", "body.source_id", "body.drone_id", "body.property_id"}


def test_malformed_json_is_a_validation_error(empty_client: TestClient) -> None:
    r = empty_client.post(f"{API}/missions", content=b"{not json",
                          headers={"Content-Type": "application/json"})
    assert r.status_code == 422 and r.json()["error"]["code"] == "VALIDATION_ERROR"


# ---------------------------------------------------------------- lifecycle
def test_start_then_complete(empty_client: TestClient) -> None:
    started(empty_client, "MSN-1")
    r = empty_client.post(f"{API}/missions/MSN-1/complete", json={"ended_at": "2026-12-09T01:25:00"})
    assert r.status_code == 200
    m = r.json()
    assert (m["status"], m["ended_at"], m["duration_seconds"]) == ("COMPLETED", "2026-12-09T01:25:00", 1500.0)
    assert m["correlation"]["up_to_date"] is True                     # no frames: nothing outstanding


def test_start_then_fail_with_reason(empty_client: TestClient) -> None:
    started(empty_client, "MSN-1")
    r = empty_client.post(f"{API}/missions/MSN-1/fail",
                          json={"ended_at": "2026-12-09T01:05:00", "reason": "Battery fault"})
    assert r.status_code == 200
    assert (r.json()["status"], r.json()["failure_reason"]) == ("FAILED", "Battery fault")


def test_repeating_the_same_start_is_a_safe_retry(empty_client: TestClient) -> None:
    started(empty_client, "MSN-1")
    r = empty_client.post(f"{API}/missions/MSN-1/start", json={"started_at": "2026-12-09T01:00:00"})
    assert r.status_code == 200 and r.json()["started_at"] == "2026-12-09T01:00:00"


def test_a_created_mission_cannot_complete(empty_client: TestClient) -> None:
    empty_client.post(f"{API}/missions", json=new_mission("MSN-1"))
    r = empty_client.post(f"{API}/missions/MSN-1/complete", json={"ended_at": "2026-12-09T01:25:00"})
    assert r.status_code == 409
    assert r.json()["error"] == {"code": "INVALID_STATE_TRANSITION", "details": None,
                                 "message": "Mission MSN-1 cannot move from CREATED to COMPLETED."}
    assert empty_client.get(f"{API}/missions/MSN-1").json()["status"] == "CREATED"


def test_a_created_mission_can_be_aborted(empty_client: TestClient) -> None:
    """Domain rule: CREATED -> FAILED is allowed (the mission never started)."""
    empty_client.post(f"{API}/missions", json=new_mission("MSN-1"))
    r = empty_client.post(f"{API}/missions/MSN-1/fail",
                          json={"ended_at": "2026-12-09T01:00:00", "reason": "Weather: flight cancelled"})
    assert r.status_code == 200
    m = r.json()
    assert (m["status"], m["started_at"]) == ("FAILED", None)
    assert m["failure_reason"] == "Weather: flight cancelled"


def test_a_failed_mission_is_final(empty_client: TestClient) -> None:
    started(empty_client, "MSN-1")
    empty_client.post(f"{API}/missions/MSN-1/fail", json={"ended_at": "2026-12-09T01:05:00", "reason": "x"})
    for action, body in (("start", {"started_at": "2026-12-09T02:00:00"}),
                         ("complete", {"ended_at": "2026-12-09T02:00:00"})):
        r = empty_client.post(f"{API}/missions/MSN-1/{action}", json=body)
        assert r.status_code == 409 and r.json()["error"]["code"] == "INVALID_STATE_TRANSITION"
    assert empty_client.get(f"{API}/missions/MSN-1").json()["status"] == "FAILED"


def test_a_completed_mission_cannot_restart(client: TestClient) -> None:
    r = client.post(f"{API}/missions/{DEMO}/start", json={"started_at": "2026-12-09T00:00:00"})
    assert r.status_code == 409 and r.json()["error"]["code"] == "INVALID_STATE_TRANSITION"


def test_ending_before_the_start_is_rejected(empty_client: TestClient) -> None:
    started(empty_client, "MSN-1")
    r = empty_client.post(f"{API}/missions/MSN-1/complete", json={"ended_at": "2026-12-09T00:59:59"})
    assert r.status_code == 422 and r.json()["error"]["code"] == "VALIDATION_ERROR"
    assert empty_client.get(f"{API}/missions/MSN-1").json()["status"] == "PROCESSING"


@pytest.mark.parametrize("stamp", ["2026-12-09T01:00:00Z", "2026-12-09T01:00:00+05:30", "yesterday", ""])
def test_timezone_aware_or_invalid_times_are_rejected(empty_client: TestClient, stamp: str) -> None:
    empty_client.post(f"{API}/missions", json=new_mission("MSN-1"))
    r = empty_client.post(f"{API}/missions/MSN-1/start", json={"started_at": stamp})
    assert r.status_code == 422 and r.json()["error"]["code"] == "VALIDATION_ERROR"
    assert empty_client.get(f"{API}/missions/MSN-1").json()["status"] == "CREATED"


def test_fail_requires_a_reason(empty_client: TestClient) -> None:
    started(empty_client, "MSN-1")
    r = empty_client.post(f"{API}/missions/MSN-1/fail", json={"ended_at": "2026-12-09T01:05:00"})
    assert r.status_code == 422 and "body.reason" in [d["field"] for d in r.json()["error"]["details"]]


def test_lifecycle_on_an_unknown_mission_is_404(empty_client: TestClient) -> None:
    r = empty_client.post(f"{API}/missions/NOPE-1/start", json={"started_at": "2026-12-09T01:00:00"})
    assert r.status_code == 404 and r.json()["error"]["code"] == "MISSION_NOT_FOUND"


# ---------------------------------------------------------------- pagination
def test_missions_are_paginated(client: TestClient) -> None:
    for n in range(1, 5):
        assert client.post(f"{API}/missions", json=new_mission(f"MSN-{n}")).status_code == 201
    pages = [client.get(f"{API}/missions", params={"page": p, "page_size": 2}).json() for p in (1, 2, 3, 4)]
    assert [len(p["items"]) for p in pages] == [2, 2, 1, 0]
    assert all(p["pagination"]["total_items"] == 5 and p["pagination"]["total_pages"] == 3 for p in pages)
    ids = [m["mission_id"] for p in pages for m in p["items"]]
    assert sorted(ids) == sorted([DEMO, "MSN-1", "MSN-2", "MSN-3", "MSN-4"])   # no duplicates, none lost


@pytest.mark.parametrize("params", [{"page": 0}, {"page": -1}, {"page_size": 0}, {"page_size": 101},
                                    {"page": "one"}])
def test_invalid_pagination_is_rejected(client: TestClient, params: dict[str, object]) -> None:
    r = client.get(f"{API}/missions", params=params)
    assert r.status_code == 422 and r.json()["error"]["code"] == "VALIDATION_ERROR"


def test_there_is_no_delete_endpoint(client: TestClient) -> None:
    r = client.delete(f"{API}/missions/{DEMO}")
    assert r.status_code == 405 and r.json()["error"]["code"] == "METHOD_NOT_ALLOWED"
    assert client.get(f"{API}/missions/{DEMO}").status_code == 200
