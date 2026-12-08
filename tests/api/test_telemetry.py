"""Telemetry, timeline and correlation endpoints."""
from __future__ import annotations

from fastapi.testclient import TestClient

API = "/api/v1"
DEMO = "AEGIS-DEMO-001"
BASE = f"{API}/missions/{DEMO}"


def at(hms: str) -> str:
    return f"2026-12-08T{hms}"


def new_mission(mission_id: str) -> dict[str, str]:
    return {"mission_id": mission_id, "mission_name": "API test mission", "source_id": "cam-test",
            "drone_id": "drone-test", "property_id": "site-test"}


# ---------------------------------------------------------------- telemetry
def test_telemetry_is_paginated_in_sequence(client: TestClient) -> None:
    body = client.get(f"{BASE}/telemetry", params={"page_size": 100}).json()
    assert body["pagination"]["total_items"] == 45 and len(body["items"]) == 45
    # the drone's counter keeps running through the link dropout, so 29-33 were never received
    assert [t["sequence"] for t in body["items"]] == [*range(1, 29), *range(34, 51)]
    first, last = body["items"][0], body["items"][-1]
    assert (first["telemetry_id"], first["timestamp"]) == (f"{DEMO}-T000001", at("00:30:00"))
    assert last["battery_pct"] == 17.95 and last["drone_id"] == "drone-01"


def test_telemetry_by_time_range_shows_the_link_dropout(client: TestClient) -> None:
    body = client.get(f"{BASE}/telemetry", params={"start_time": at("00:43:00"),
                                                   "end_time": at("00:47:00")}).json()
    assert [t["timestamp"] for t in body["items"]] == [at("00:43:00"), at("00:43:30"),
                                                       at("00:46:30"), at("00:47:00")]


def test_telemetry_of_an_unknown_mission_is_404(client: TestClient) -> None:
    r = client.get(f"{API}/missions/NOPE-1/telemetry")
    assert r.status_code == 404 and r.json()["error"]["code"] == "MISSION_NOT_FOUND"


def test_telemetry_rejects_a_reversed_range(client: TestClient) -> None:
    r = client.get(f"{BASE}/telemetry", params={"start_time": at("00:50:00"), "end_time": at("00:40:00")})
    assert r.status_code == 422 and r.json()["error"]["code"] == "INVALID_TIME_RANGE"


# ---------------------------------------------------------------- timeline
def test_timeline_runs_from_start_to_completion(client: TestClient) -> None:
    body = client.get(f"{BASE}/timeline", params={"page_size": 100}).json()
    kinds = [e["kind"] for e in body["entries"]]
    assert kinds[0] == "MISSION_STARTED" and kinds[-1] == "MISSION_COMPLETED" and kinds.count("FRAME") == 24
    times = [e["timestamp"] for e in body["entries"]]
    assert times == sorted(times)
    assert all((e["frame"] is not None) == (e["kind"] == "FRAME") for e in body["entries"])
    assert body["mission"]["mission_id"] == DEMO
    assert body["pagination"] == {"page": 1, "page_size": 100, "total_items": 24, "total_pages": 1}


def test_timeline_pages_over_frames(client: TestClient) -> None:
    first = client.get(f"{BASE}/timeline", params={"page": 1, "page_size": 10}).json()
    last = client.get(f"{BASE}/timeline", params={"page": 3, "page_size": 10}).json()
    assert first["entries"][0]["kind"] == "MISSION_STARTED" and first["entries"][-1]["kind"] == "FRAME"
    assert last["entries"][-1]["kind"] == "MISSION_COMPLETED" and len(last["entries"]) == 5
    assert first["pagination"]["total_pages"] == 3


def test_timeline_of_a_failed_mission_ends_with_the_reason(empty_client: TestClient) -> None:
    empty_client.post(f"{API}/missions", json=new_mission("MSN-1"))
    empty_client.post(f"{API}/missions/MSN-1/start", json={"started_at": "2026-12-09T01:00:00"})
    empty_client.post(f"{API}/missions/MSN-1/fail", json={"ended_at": "2026-12-09T01:05:00",
                                                          "reason": "Battery fault"})
    entries = empty_client.get(f"{API}/missions/MSN-1/timeline").json()["entries"]
    assert [e["kind"] for e in entries] == ["MISSION_STARTED", "MISSION_FAILED"]
    assert "Battery fault" in entries[-1]["summary"]


def test_timeline_of_an_unknown_mission_is_404(client: TestClient) -> None:
    r = client.get(f"{API}/missions/NOPE-1/timeline")
    assert r.status_code == 404 and r.json()["error"]["code"] == "MISSION_NOT_FOUND"


# ---------------------------------------------------------------- correlation
def test_correlations_report_every_frame(client: TestClient) -> None:
    items = client.get(f"{BASE}/correlations", params={"page_size": 100}).json()["items"]
    assert len(items) == 24
    qualities = [i["correlation"]["quality"] for i in items]
    assert [qualities.count(q) for q in ("EXACT", "APPROXIMATE", "MISSING")] == [13, 9, 2]
    missing = [i["timestamp"] for i in items if i["correlation"]["quality"] == "MISSING"]
    assert missing == [at("00:44:50"), at("00:45:15")]                    # inside the link dropout
    assert all(i["correlation"]["telemetry_id"] is None for i in items
               if i["correlation"]["quality"] == "MISSING")
    conflicts = [i["timestamp"] for i in items if i["correlation"]["location_conflict"]]
    assert conflicts == [at("00:48:55")]


def test_correlation_times_are_not_labelled_as_utc(client: TestClient) -> None:
    item = client.get(f"{BASE}/correlations", params={"page_size": 1}).json()["items"][0]
    assert item["timestamp"] == at("00:30:00")                            # site-local, no offset


def test_re_running_correlation_is_deterministic(client: TestClient) -> None:
    before = client.get(f"{BASE}/correlations", params={"page_size": 100}).json()["items"]
    r = client.post(f"{BASE}/correlate")
    assert r.status_code == 200
    assert r.json() == {"mission_id": DEMO, "tolerance_seconds": 10.0, "frames": 24, "exact": 13,
                        "approximate": 9, "missing": 2, "location_conflicts": 1}
    after = client.get(f"{BASE}/correlations", params={"page_size": 100}).json()["items"]

    def comparable(items: list[dict[str, dict[str, object]]]) -> list[object]:
        return [{k: v for k, v in i["correlation"].items() if k != "correlated_at"} for i in items]

    assert comparable(after) == comparable(before)


def test_correlate_uses_the_configured_tolerance(demo_db: str) -> None:
    from aegis.core.config import Settings
    from aegis.interfaces.api.app import create_app

    with TestClient(create_app(Settings(database_path=demo_db, telemetry_tolerance_seconds=1))) as c:
        report = c.post(f"{BASE}/correlate").json()
    assert report["tolerance_seconds"] == 1.0
    assert report["exact"] == 13 and report["missing"] > 2                # wider gaps now go unmatched
    assert report["exact"] + report["approximate"] + report["missing"] == 24


def test_correlations_of_an_unknown_mission_are_404(client: TestClient) -> None:
    for method, url in (("GET", f"{API}/missions/NOPE-1/correlations"),
                        ("POST", f"{API}/missions/NOPE-1/correlate")):
        r = client.request(method, url)
        assert r.status_code == 404 and r.json()["error"]["code"] == "MISSION_NOT_FOUND"


def test_a_mission_without_frames_has_nothing_to_correlate(empty_client: TestClient) -> None:
    empty_client.post(f"{API}/missions", json=new_mission("MSN-1"))
    assert empty_client.get(f"{API}/missions/MSN-1/correlations").json()["items"] == []
    report = empty_client.post(f"{API}/missions/MSN-1/correlate").json()
    assert (report["frames"], report["exact"], report["approximate"], report["missing"]) == (0, 0, 0, 0)
