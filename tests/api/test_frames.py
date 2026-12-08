"""Video frame endpoints: list, filters, plain-text search, lookup."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

API = "/api/v1"
DEMO = "AEGIS-DEMO-001"
FRAMES = f"{API}/missions/{DEMO}/frames"


def at(hms: str) -> str:
    return f"2026-12-08T{hms}"


def stamps(body: dict[str, list[dict[str, object]]]) -> list[object]:
    return [f["timestamp"] for f in body["items"]]


def test_list_frames_in_time_order_with_pagination(client: TestClient) -> None:
    body = client.get(FRAMES, params={"page_size": 100}).json()
    assert body["pagination"] == {"page": 1, "page_size": 100, "total_items": 24, "total_pages": 1}
    assert len(body["items"]) == 24 and stamps(body) == sorted(stamps(body))
    first = body["items"][0]
    assert (first["frame_id"], first["frame_number"], first["timestamp"]) == (
        f"{DEMO}-F000001", 1, at("00:30:00"))
    assert first["mission_id"] == DEMO and first["metadata"]["data_origin"] == "simulated"


def test_frame_pages_do_not_overlap(client: TestClient) -> None:
    pages = [client.get(FRAMES, params={"page": p, "page_size": 10}).json() for p in (1, 2, 3)]
    ids = [f["frame_id"] for p in pages for f in p["items"]]
    assert [len(p["items"]) for p in pages] == [10, 10, 4] and len(set(ids)) == 24
    assert pages[0]["pagination"]["total_pages"] == 3


def test_filter_by_location(client: TestClient) -> None:
    body = client.get(FRAMES, params={"location": "Zone C", "page_size": 100}).json()
    assert body["items"] and {f["location_id"] for f in body["items"]} == {"Zone C"}
    assert body["pagination"]["total_items"] == len(body["items"])


def test_filter_by_time_window(client: TestClient) -> None:
    body = client.get(FRAMES, params={"start_time": at("00:47:00"), "end_time": at("00:48:00")}).json()
    assert stamps(body) == [at("00:47:00"), at("00:47:30")]


def test_list_with_search_text(client: TestClient) -> None:
    body = client.get(FRAMES, params={"search": "WHITE VAN"}).json()           # case-insensitive
    assert stamps(body) == [at("00:37:07"), at("00:38:00"), at("00:43:20")]


def test_search_endpoint_matches_the_list_filter(client: TestClient) -> None:
    body = client.get(f"{FRAMES}/search", params={"q": "white van"}).json()
    assert stamps(body) == [at("00:37:07"), at("00:38:00"), at("00:43:20")]
    assert all(f["correlation"] is not None for f in body["items"])


def test_search_combined_with_location(client: TestClient) -> None:
    body = client.get(f"{FRAMES}/search", params={"q": "person", "location": "Gate B"}).json()
    assert body["pagination"]["total_items"] == 2


def test_search_with_no_match_is_an_empty_page(client: TestClient) -> None:
    body = client.get(f"{FRAMES}/search", params={"q": "helicopter"}).json()
    assert body == {"items": [], "pagination": {"page": 1, "page_size": 20, "total_items": 0,
                                                "total_pages": 0}}


@pytest.mark.parametrize("text", ["%", "_", "' OR 1=1 --", "\\"])
def test_search_text_is_treated_literally(client: TestClient, text: str) -> None:
    """Wildcards and quotes are data, not query syntax."""
    r = client.get(f"{FRAMES}/search", params={"q": text})
    assert r.status_code == 200 and r.json()["pagination"]["total_items"] == 0


@pytest.mark.parametrize("params", [{}, {"q": ""}, {"q": "x" * 201}])
def test_search_requires_bounded_text(client: TestClient, params: dict[str, str]) -> None:
    r = client.get(f"{FRAMES}/search", params=params)
    assert r.status_code == 422 and r.json()["error"]["code"] == "VALIDATION_ERROR"


def test_reversed_time_range_is_rejected(client: TestClient) -> None:
    r = client.get(FRAMES, params={"start_time": at("00:50:00"), "end_time": at("00:40:00")})
    assert r.status_code == 422
    assert r.json()["error"] == {"code": "INVALID_TIME_RANGE", "message": "end_time is before start_time.",
                                 "details": None}


@pytest.mark.parametrize("stamp", ["2026-12-08T00:40:00Z", "2026-12-08T00:40:00+00:00", "not-a-time"])
def test_timezone_aware_filters_are_rejected_not_converted(client: TestClient, stamp: str) -> None:
    r = client.get(FRAMES, params={"start_time": stamp})
    assert r.status_code == 422
    err = r.json()["error"]
    assert err["code"] == "VALIDATION_ERROR" and err["details"][0]["field"] == "query.start_time"


def test_frames_of_an_unknown_mission_are_404(client: TestClient) -> None:
    for url in (f"{API}/missions/NOPE-1/frames", f"{API}/missions/NOPE-1/frames/search?q=van"):
        r = client.get(url)
        assert r.status_code == 404 and r.json()["error"]["code"] == "MISSION_NOT_FOUND"


def test_get_frame_with_its_telemetry_match(client: TestClient) -> None:
    r = client.get(f"{API}/frames/{DEMO}-F012811")
    assert r.status_code == 200
    f = r.json()
    assert f["timestamp"] == at("00:37:07") and "unknown white van" in f["description"]
    c = f["correlation"]
    assert c["quality"] == "APPROXIMATE" and c["telemetry_id"] == f"{DEMO}-T000015"
    assert c["telemetry"]["telemetry_id"] == f"{DEMO}-T000015" and c["tolerance_seconds"] == 10.0
    assert f["image_reference"] is None or isinstance(f["image_reference"], str)


def test_unknown_frame_is_404(client: TestClient) -> None:
    r = client.get(f"{API}/frames/{DEMO}-F999999")
    assert r.status_code == 404
    assert r.json()["error"] == {"code": "FRAME_NOT_FOUND", "details": None,
                                 "message": f"Frame {DEMO}-F999999 does not exist."}


@pytest.mark.parametrize("bad", ["not-a-frame", f"{DEMO}-F12", f"{DEMO}-FABCDEF", "x" * 80 + "-F000001"])
def test_malformed_frame_ids_are_rejected(client: TestClient, bad: str) -> None:
    r = client.get(f"{API}/frames/{bad}")
    assert r.status_code == 422 and r.json()["error"]["code"] == "VALIDATION_ERROR"


@pytest.mark.parametrize("path", ["../../etc/passwd", "..%2F..%2Fetc%2Fpasswd", "C:%5CWindows%5Cwin.ini"])
def test_path_like_frame_ids_never_reach_the_filesystem(client: TestClient, path: str) -> None:
    r = client.get(f"{API}/frames/{path}")
    assert r.status_code in (404, 422)
    assert "root:" not in r.text and "[fonts]" not in r.text and "error" in r.json()
