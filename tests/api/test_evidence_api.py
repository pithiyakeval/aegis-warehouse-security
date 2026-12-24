"""Phase 1.7 evidence endpoints: analysis (read, localhost-only write), incidents, dossier,
review, derived events, frame evidence and the evidence-ID resolver.

Real app, real lifespan, a temporary SQLite FILE per test; nothing in the application is mocked.
"""
from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from datetime import datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient

from aegis.bootstrap.container import build_incident_reviews, build_video_intelligence
from aegis.core.config import Settings
from aegis.domain.incidents.review import ReviewStatus
from aegis.domain.video import VideoFrame, VideoMission
from aegis.infrastructure.database.sqlite.backup import table_digests
from aegis.infrastructure.database.sqlite.video_repositories import (
    SQLiteMissionRepository,
    SQLiteVideoFrameRepository,
)
from aegis.interfaces.api.app import create_app

API = "/api/v1"
DEMO = "AEGIS-DEMO-001"
I1, I2, I3 = (f"{DEMO}-I00{n}" for n in (1, 2, 3))
LOCAL = ("127.0.0.1", 50000)
REMOTE = ("192.0.2.10", 50000)          # TEST-NET-1: never this machine


def local_client(db_path: str, **settings: Any) -> TestClient:
    return TestClient(create_app(Settings(database_path=db_path, **settings)), client=LOCAL)


@pytest.fixture
def local(demo_db: str) -> Iterator[TestClient]:
    """Demo mission, not analysed yet; requests come from 127.0.0.1."""
    with local_client(demo_db) as c:
        yield c


@pytest.fixture
def analysed(local: TestClient) -> TestClient:
    assert local.post(f"{API}/missions/{DEMO}/analysis").status_code == 201
    return local


def error_code(r: Any) -> str:
    code: str = r.json()["error"]["code"]
    return code


def digests(db_path: str) -> dict[str, tuple[int, str]]:
    with sqlite3.connect(db_path) as db:
        return table_digests(db)


# ---------------------------------------------------------------- analysis
def test_analysis_is_not_found_before_it_runs(local: TestClient) -> None:
    r = local.get(f"{API}/missions/{DEMO}/analysis")
    assert r.status_code == 404 and error_code(r) == "ANALYSIS_NOT_FOUND"
    r = local.get(f"{API}/missions/NO-SUCH-MISSION/analysis")
    assert r.status_code == 404 and error_code(r) == "MISSION_NOT_FOUND"


def test_post_is_idempotent_201_then_200(local: TestClient, demo_db: str) -> None:
    first = local.post(f"{API}/missions/{DEMO}/analysis")
    assert first.status_code == 201 and first.json()["outcome"] == "CREATED"
    after_first = digests(demo_db)
    second = local.post(f"{API}/missions/{DEMO}/analysis")
    assert second.status_code == 200 and second.json()["outcome"] == "UNCHANGED"
    assert digests(demo_db) == after_first                             # nothing written the second time
    a, b = first.json(), second.json()
    assert a["analysis"] == b["analysis"] and a["provenance"] == b["provenance"]
    stored = local.get(f"{API}/missions/{DEMO}/analysis").json()
    assert stored["analysis"] == a["analysis"]


def test_stored_analysis_states_provenance_and_limitations(analysed: TestClient) -> None:
    body = analysed.get(f"{API}/missions/{DEMO}/analysis").json()
    assert body["simulated"] is True
    assert body["analysis"]["analysis_version"] == 2 and body["analysis"]["provenance_recorded"] is True
    assert body["analysis"]["incident_count"] == 3
    p = body["provenance"]
    assert p == {**p, "source": "SIMULATED", "perception_modality": "TEXT_DESCRIPTION",
                 "perception_method": "keyword", "simulated_perception": True, "producer": "mission-analysis",
                 "analysis_version": 2}
    assert any("TEXT descriptions" in note for note in body["limitations"])


def test_post_from_another_machine_is_refused_and_writes_nothing(demo_db: str) -> None:
    before = digests(demo_db)
    with TestClient(create_app(Settings(database_path=demo_db)), client=REMOTE) as c:
        r = c.post(f"{API}/missions/{DEMO}/analysis")
        assert r.status_code == 403 and error_code(r) == "LOCALHOST_ONLY"
        assert c.get(f"{API}/missions/{DEMO}/analysis").status_code == 404
    with TestClient(create_app(Settings(database_path=demo_db))) as c:          # host "testclient": not an IP
        assert error_code(c.post(f"{API}/missions/{DEMO}/analysis")) == "LOCALHOST_ONLY"
    assert digests(demo_db) == before


@pytest.mark.parametrize("host", ["0.0.0.0", "192.168.1.20", "example.org"])
def test_post_does_not_exist_when_the_api_is_not_bound_to_loopback(demo_db: str, host: str) -> None:
    with local_client(demo_db, api_host=host) as c:
        assert "post" not in c.get("/openapi.json").json()["paths"][f"{API}/missions/{{mission_id}}/analysis"]
        r = c.post(f"{API}/missions/{DEMO}/analysis")
        assert r.status_code == 405 and error_code(r) == "METHOD_NOT_ALLOWED"
        assert c.get(f"{API}/missions/{DEMO}/analysis").status_code == 404      # reads still work


@pytest.mark.parametrize("host", ["127.0.0.1", "127.0.0.2", "::1", "localhost"])
def test_post_exists_on_loopback_hosts(demo_db: str, host: str) -> None:
    with local_client(demo_db, api_host=host) as c:
        assert c.post(f"{API}/missions/{DEMO}/analysis").status_code == 201


def test_unfinished_mission_is_not_ready(local: TestClient) -> None:
    body = {"mission_id": "MSN-RUNNING", "mission_name": "x", "source_id": "c", "drone_id": "d",
            "property_id": "p"}
    assert local.post(f"{API}/missions", json=body).status_code == 201
    r = local.post(f"{API}/missions/MSN-RUNNING/analysis")
    assert r.status_code == 409 and error_code(r) == "MISSION_NOT_READY"
    assert "Nothing was written" in r.json()["error"]["message"]
    r = local.post(f"{API}/missions/NO-SUCH-MISSION/analysis")
    assert r.status_code == 404 and error_code(r) == "MISSION_NOT_FOUND"


# ---------------------------------------------------------------- incidents
def test_incidents_are_listed_with_review_status(analysed: TestClient) -> None:
    body = analysed.get(f"{API}/missions/{DEMO}/incidents").json()
    assert [i["incident_id"] for i in body["items"]] == [I1, I2, I3]
    assert body["pagination"]["total_items"] == 3
    assert {i["review_status"] for i in body["items"]} == {"NEW"}
    assert all(i["level"] in {"LOW", "MEDIUM", "HIGH", "CRITICAL"} for i in body["items"])


def test_incident_filters_and_paging(analysed: TestClient) -> None:
    every = analysed.get(f"{API}/missions/{DEMO}/incidents").json()["items"]
    order = ["LOW", "MEDIUM", "HIGH", "CRITICAL"]
    for level in order:
        got = analysed.get(f"{API}/missions/{DEMO}/incidents", params={"min_level": level}).json()["items"]
        assert [i["incident_id"] for i in got] == \
            [i["incident_id"] for i in every if order.index(i["level"]) >= order.index(level)]
    for status in ("OPEN", "CLOSED"):
        got = analysed.get(f"{API}/missions/{DEMO}/incidents", params={"auto_status": status}).json()["items"]
        want = [i["incident_id"] for i in every if i["auto_status"] == status]
        assert [i["incident_id"] for i in got] == want
    page = analysed.get(f"{API}/missions/{DEMO}/incidents", params={"page": 2, "page_size": 2}).json()
    assert [i["incident_id"] for i in page["items"]] == [I3] and page["pagination"]["total_pages"] == 2
    r = analysed.get(f"{API}/missions/{DEMO}/incidents", params={"min_level": "SEVERE"})
    assert r.status_code == 422 and error_code(r) == "VALIDATION_ERROR"


def test_fleet_incidents_match_the_per_mission_list(analysed: TestClient) -> None:
    fleet = analysed.get(f"{API}/incidents", params={"page_size": 100}).json()
    mission = analysed.get(f"{API}/missions/{DEMO}/incidents", params={"page_size": 100}).json()
    assert fleet["items"] == mission["items"]                    # same records, same order, same shape
    assert fleet["pagination"]["total_items"] == 3
    assert (fleet["mission_total"], fleet["missions_read"], fleet["missions_truncated"]) == (1, 1, False)


def test_fleet_incident_filters_and_paging(analysed: TestClient) -> None:
    every = analysed.get(f"{API}/incidents").json()["items"]
    order = ["LOW", "MEDIUM", "HIGH", "CRITICAL"]
    for level in order:
        got = analysed.get(f"{API}/incidents", params={"min_level": level}).json()
        want = [i["incident_id"] for i in every if order.index(i["level"]) >= order.index(level)]
        assert [i["incident_id"] for i in got["items"]] == want
        assert got["pagination"]["total_items"] == len(want)
    for status in ("OPEN", "CLOSED"):
        got = analysed.get(f"{API}/incidents", params={"auto_status": status}).json()["items"]
        expected = [i["incident_id"] for i in every if i["auto_status"] == status]
        assert [i["incident_id"] for i in got] == expected
    assert len(analysed.get(f"{API}/incidents", params={"review_status": "NEW"}).json()["items"]) == 3
    assert analysed.get(f"{API}/incidents", params={"review_status": "RESOLVED"}).json()["items"] == []
    page = analysed.get(f"{API}/incidents", params={"page": 2, "page_size": 2}).json()
    assert [i["incident_id"] for i in page["items"]] == [I3] and page["pagination"]["total_pages"] == 2
    for bad in ({"min_level": "SEVERE"}, {"review_status": "DONE"}, {"page_size": 101}, {"page": 0}):
        r = analysed.get(f"{API}/incidents", params=bad)
        assert r.status_code == 422 and error_code(r) == "VALIDATION_ERROR", bad


def test_fleet_incidents_are_empty_before_any_analysis(local: TestClient, demo_db: str) -> None:
    before = digests(demo_db)
    body = local.get(f"{API}/incidents").json()
    assert body["items"] == [] and body["pagination"]["total_items"] == 0 and body["mission_total"] == 1
    assert digests(demo_db) == before                            # a read writes nothing


def test_unanalysed_mission_has_no_incidents(local: TestClient) -> None:
    body = local.get(f"{API}/missions/{DEMO}/incidents").json()
    assert body["items"] == [] and body["pagination"]["total_items"] == 0
    assert error_code(local.get(f"{API}/missions/NOPE/incidents")) == "MISSION_NOT_FOUND"


# ---------------------------------------------------------------- dossier and review
def test_dossier_carries_all_evidence_and_a_stable_fingerprint(analysed: TestClient) -> None:
    d = analysed.get(f"{API}/incidents/{I2}").json()
    assert d["incident"]["incident_id"] == I2 and d["mission"]["mission_id"] == DEMO
    assert d["truncated"] is False and len(d["fingerprint"]) == 64
    assert {h["hit_id"] for h in d["hits"]} == set(d["incident"]["evidence_hit_ids"])
    assert {b["hit_id"] for b in d["basis"]} <= {h["hit_id"] for h in d["hits"]}
    allowed = set(d["allowed_ids"])
    shown = {DEMO, I2, *(h["hit_id"] for h in d["hits"]), *(b["evidence_id"] for b in d["basis"]),
             *(f["frame_id"] for f in d["frames"]), *(n["notification_id"] for n in d["notifications"]),
             *(x["detection_id"] for f in d["frames"] for x in f["detections"])}
    assert shown <= allowed
    assert analysed.get(f"{API}/incidents/{I2}").json()["fingerprint"] == d["fingerprint"]


def test_dossier_can_be_truncated(analysed: TestClient) -> None:
    full = analysed.get(f"{API}/incidents/{I2}").json()                # two hits on two frames
    assert len(full["frames"]) == 2 and full["truncated"] is False
    cut = analysed.get(f"{API}/incidents/{I2}", params={"max_frames": 1}).json()
    assert cut["truncated"] is True and len(cut["frames"]) == 1 and len(cut["hits"]) == 1
    assert set(full["incident"]["evidence_hit_ids"]) <= set(cut["allowed_ids"])
    assert any("Only the first 1 of 2" in note for note in cut["limitations"])
    assert cut["fingerprint"] != full["fingerprint"]


@pytest.mark.parametrize("max_frames", [0, 201])
def test_dossier_frame_limit_is_validated(analysed: TestClient, max_frames: int) -> None:
    r = analysed.get(f"{API}/incidents/{I1}", params={"max_frames": max_frames})
    assert r.status_code == 422 and error_code(r) == "VALIDATION_ERROR"


def test_unknown_and_malformed_incidents(analysed: TestClient) -> None:
    for path in (f"/incidents/{DEMO}-I009", f"/incidents/{DEMO}-I009/review"):
        r = analysed.get(API + path)
        assert r.status_code == 404 and error_code(r) == "EVIDENCE_NOT_FOUND"
    for bad in ("INC-1", "not-an-incident"):
        r = analysed.get(f"{API}/incidents/{bad}")
        assert r.status_code == 422 and error_code(r) == "VALIDATION_ERROR"


def test_review_is_read_only_and_shows_dashboard_changes(analysed: TestClient, demo_db: str) -> None:
    r = analysed.get(f"{API}/incidents/{I2}/review").json()
    assert r == {"incident_id": I2, "status": "NEW", "assignee": None, "version": 0, "updated_at": None,
                 "notes": [], "audit": []}
    reviews = build_incident_reviews(Settings(database_path=demo_db))
    try:
        reviews.service.change_status(I2, ReviewStatus.ACKNOWLEDGED, "Asha")
        reviews.service.add_note(I2, "Checked the gate camera.", "Asha")
    finally:
        reviews.close()
    r = analysed.get(f"{API}/incidents/{I2}/review").json()
    assert r["status"] == "ACKNOWLEDGED" and r["version"] == 1
    assert [n["text"] for n in r["notes"]] == ["Checked the gate camera."]
    assert [a["action"] for a in r["audit"]] == ["STATUS_CHANGED", "NOTE_ADDED"]
    assert all(a["audit_id"].startswith("AUD-") for a in r["audit"])
    listed = analysed.get(f"{API}/missions/{DEMO}/incidents").json()["items"]
    assert {i["incident_id"]: i["review_status"] for i in listed}[I2] == "ACKNOWLEDGED"
    for method in ("post", "put", "patch", "delete"):                   # no review writes in the API
        assert getattr(analysed, method)(f"{API}/incidents/{I2}/review").status_code == 405


# ---------------------------------------------------------------- events
def test_events_are_derived_in_causal_order(analysed: TestClient) -> None:
    body = analysed.get(f"{API}/missions/{DEMO}/events", params={"page_size": 100}).json()
    events = body["items"]
    assert events[0]["kind"] == "MISSION_STARTED"
    kinds = {e["kind"] for e in events}
    assert {"FRAME", "DETECTION", "RULE_HIT", "INCIDENT_OPENED", "NOTIFICATION"} <= kinds
    assert all(e["subject_id"] in e["refs"] for e in events)
    times = [datetime.fromisoformat(e["occurred_at"]) for e in events if e["occurred_at"]]
    assert times == sorted(times)


def test_events_filter_by_kind_and_time(analysed: TestClient, demo_db: str) -> None:
    hits = analysed.get(f"{API}/missions/{DEMO}/events",
                        params=[("kind", "RULE_HIT"), ("kind", "NOTIFICATION"), ("page_size", 100)]).json()
    assert {e["kind"] for e in hits["items"]} == {"RULE_HIT", "NOTIFICATION"}
    every = analysed.get(f"{API}/missions/{DEMO}/events", params={"page_size": 100}).json()["items"]
    t = sorted({e["occurred_at"] for e in every if e["occurred_at"]})[len(every) // 3]
    later = analysed.get(f"{API}/missions/{DEMO}/events", params={"start_time": t, "page_size": 100}).json()
    assert later["items"] and all(e["occurred_at"] >= t for e in later["items"])
    before = analysed.get(f"{API}/missions/{DEMO}/events", params={"end_time": t, "page_size": 100}).json()
    assert all(e["occurred_at"] < t for e in before["items"])                     # end is exclusive
    assert later["pagination"]["total_items"] + before["pagination"]["total_items"] == len(every)


def test_review_actions_have_system_time_only(analysed: TestClient, demo_db: str) -> None:
    reviews = build_incident_reviews(Settings(database_path=demo_db))
    try:
        reviews.service.change_status(I1, ReviewStatus.ACKNOWLEDGED, "Asha")
    finally:
        reviews.close()
    events = analysed.get(f"{API}/missions/{DEMO}/events", params={"kind": "REVIEW_ACTION"}).json()["items"]
    assert len(events) == 1 and events[0]["occurred_at"] is None and events[0]["recorded_at"]
    assert events[0]["provenance"] is None
    timed = analysed.get(f"{API}/missions/{DEMO}/events",
                         params={"kind": "REVIEW_ACTION", "start_time": "2000-01-01T00:00:00"}).json()
    assert timed["items"] == []                                                   # no site time to filter


@pytest.mark.parametrize("params", [{"end_time": "2026-12-08T00:00:00", "start_time": "2026-12-08T00:00:00"},
                                    {"start_time": "2026-12-08T00:00:00Z"}, {"kind": "TELEMETRY"}])
def test_invalid_event_queries(analysed: TestClient, params: dict[str, str]) -> None:
    assert analysed.get(f"{API}/missions/{DEMO}/events", params=params).status_code == 422


# ---------------------------------------------------------------- frame evidence
def test_frame_evidence_links_detections_hits_basis_and_notifications(analysed: TestClient) -> None:
    dossier = analysed.get(f"{API}/incidents/{I1}").json()
    frame_id = dossier["hits"][0]["frame_id"]
    e = analysed.get(f"{API}/frames/{frame_id}/evidence").json()
    assert e["frame"]["frame_id"] == frame_id and e["frame"]["analysis"] is not None
    assert e["hits"] and all(h["frame_id"] == frame_id for h in e["hits"])
    assert set(e["incident_of_hit"]) == {h["hit_id"] for h in e["hits"]}
    assert all(d["detection_id"].startswith(f"{frame_id}-D") for d in e["frame"]["detections"])
    assert {b["evidence_id"] for b in e["basis"]} <= set(e["refs"])
    assert e["provenance"]["simulated_perception"] is True


def test_frame_evidence_before_analysis_and_unknown_frames(local: TestClient) -> None:
    frame_id = local.get(f"{API}/missions/{DEMO}/frames").json()["items"][0]["frame_id"]
    e = local.get(f"{API}/frames/{frame_id}/evidence").json()
    assert e["frame"]["analysis"] is None and e["hits"] == []
    assert e["provenance"]["producer"] == "video-ingestion"
    r = local.get(f"{API}/frames/{DEMO}-F999999/evidence")
    assert r.status_code == 404 and error_code(r) == "EVIDENCE_NOT_FOUND"


# ---------------------------------------------------------------- resolver
def test_every_id_the_api_returns_resolves_to_a_persisted_record(analysed: TestClient) -> None:
    """Acceptance criterion 3: dossiers, frame evidence and every event's refs."""
    ids: set[str] = set()
    for incident_id in (I1, I2, I3):
        ids |= set(analysed.get(f"{API}/incidents/{incident_id}").json()["allowed_ids"])
    events = analysed.get(f"{API}/missions/{DEMO}/events", params={"page_size": 100}).json()
    assert events["pagination"]["total_items"] <= 100
    ids |= {r for e in events["items"] for r in e["refs"]}
    frame_ids = {e["subject_id"] for e in events["items"] if e["kind"] == "FRAME"}
    for frame_id in frame_ids:
        ids |= set(analysed.get(f"{API}/frames/{frame_id}/evidence").json()["refs"])
    assert len(frame_ids) == 24
    for evidence_id in sorted(ids):
        r = analysed.get(f"{API}/evidence/{evidence_id}")
        assert r.status_code == 200, evidence_id
        item = r.json()
        assert item["evidence_id"] == evidence_id and item["scope"] == "PERSISTED"
        assert item["mission_id"] == DEMO and evidence_id not in item["refs"]


def test_resolver_errors(analysed: TestClient) -> None:
    for evidence_id in ("OBS-3", "INC-1"):
        r = analysed.get(f"{API}/evidence/{evidence_id}")
        assert r.status_code == 404 and error_code(r) == "SESSION_SCOPED_EVIDENCE"
    for evidence_id in (f"{DEMO}-I009", "AUD-99", "nothing-here"):
        r = analysed.get(f"{API}/evidence/{evidence_id}")
        assert r.status_code == 404 and error_code(r) == "EVIDENCE_NOT_FOUND"
    r = analysed.get(f"{API}/evidence/{'x' * 121}")
    assert r.status_code == 422


def test_ambiguous_id_is_409_with_every_candidate(demo_db: str) -> None:
    store = build_video_intelligence(Settings(database_path=demo_db))
    try:
        missions = SQLiteMissionRepository(store._database)
        t0 = datetime(2026, 12, 8, 1, 0)
        for mid in ("AB", "AB-F000001"):                   # the second predates D10; stored directly
            missions.add(VideoMission(mission_id=mid, mission_name="x", source_id="c", drone_id="d",
                                      property_id="p", status="PROCESSING", started_at=t0))
        SQLiteVideoFrameRepository(store._database).add(VideoFrame(
            mission_id="AB", frame_number=1, timestamp=datetime(2026, 12, 8, 1, 0, 1), description="quiet",
            source_id="c"))
    finally:
        store.close()
    with local_client(demo_db) as c:
        r = c.get(f"{API}/evidence/AB-F000001")
    assert r.status_code == 409 and error_code(r) == "AMBIGUOUS_EVIDENCE_ID"
    candidates = r.json()["error"]["details"]["candidates"]
    assert sorted((x["kind"], x["mission_id"]) for x in candidates) == [("FRAME", "AB"),
                                                                         ("MISSION", "AB-F000001")]


# ---------------------------------------------------------------- registry (2026-12-16, additive, read-only)
def registry(client: TestClient, **params: Any) -> dict[str, Any]:
    r = client.get(f"{API}/evidence", params={"page_size": 100, **params})
    assert r.status_code == 200, r.text
    body: dict[str, Any] = r.json()
    return body


def every_entry(client: TestClient, **params: Any) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    page = 1
    while True:
        body = registry(client, page=page, **params)
        items += body["items"]
        if page >= body["pagination"]["total_pages"]:
            return items
        page += 1


def test_the_registry_lists_every_stored_record_and_each_resolves(analysed: TestClient) -> None:
    items = every_entry(analysed)
    assert len({i["evidence_id"] for i in items}) == len(items)
    analysis = analysed.get(f"{API}/missions/{DEMO}/analysis").json()["analysis"]
    kinds = {k: [i for i in items if i["kind"] == k] for k in {i["kind"] for i in items}}
    assert len(kinds["FRAME"]) == 24 and len(kinds["MISSION"]) == 1
    assert len(kinds["INCIDENT"]) == analysis["incident_count"] == 3
    assert len(kinds["RULE_HIT"]) == analysis["hit_count"]
    assert len(kinds["NOTIFICATION"]) == analysis["notification_count"]
    for item in items[::7]:                                          # a sample: every 7th record
        resolved = analysed.get(f"{API}/evidence/{item['evidence_id']}").json()
        assert (resolved["kind"], resolved["mission_id"]) == (item["kind"], item["mission_id"])
    incident = kinds["INCIDENT"][0]
    assert incident["level"] in ("LOW", "MEDIUM", "HIGH", "CRITICAL") and incident["scope"] == "PERSISTED"
    occurred = incident["occurred_at"]
    assert occurred and "+" not in occurred and not occurred.endswith("Z")
    assert incident["recorded_at"].endswith("Z") and incident["analysed_at"] == incident["recorded_at"]


def test_the_registry_reports_fingerprint_coverage_not_verification(
        analysed: TestClient, local: TestClient) -> None:
    for item in every_entry(analysed):
        inputs = item["kind"] in ("MISSION", "FRAME", "TELEMETRY")
        assert item["fingerprint_scope"] == ("ANALYSIS_INPUT" if inputs else "ANALYSIS_OUTPUT")
        assert "verified" not in item                                 # nothing claims a check


def test_before_analysis_only_inputs_are_listed_and_none_is_covered(local: TestClient) -> None:
    items = every_entry(local)
    assert {i["kind"] for i in items} == {"MISSION", "FRAME", "TELEMETRY"}
    assert {i["fingerprint_scope"] for i in items} == {"NOT_COVERED"}
    assert {i["analysis_version"] for i in items} == {None}


def test_registry_filters_and_paging(analysed: TestClient) -> None:
    every = every_entry(analysed)
    hits = registry(analysed, kind=["RULE_HIT", "INCIDENT"])
    assert {i["kind"] for i in hits["items"]} == {"RULE_HIT", "INCIDENT"}
    assert hits["pagination"]["total_items"] == sum(i["kind"] in ("RULE_HIT", "INCIDENT") for i in every)
    gate = registry(analysed, q="GATE")["items"]
    assert gate and all("gate" in (i["evidence_id"] + i["summary"]).lower() for i in gate)
    place = next(i["location"] for i in every if i["location"])
    assert all(i["location"] == place for i in registry(analysed, location=place)["items"])
    when = next(i["occurred_at"] for i in every if i["kind"] == "INCIDENT")
    exact = registry(analysed, start_time=when, end_time=when)["items"]
    assert exact and {i["occurred_at"] for i in exact} == {when}
    assert registry(analysed, mission_id=DEMO)["pagination"]["total_items"] == len(every)
    first = registry(analysed, page_size=10)["items"]
    second = registry(analysed, page=2, page_size=10)["items"]
    assert first + second == every[:20]


@pytest.mark.parametrize("params", [
    {"kind": "SESSION_OBSERVATION"}, {"kind": "EVERYTHING"}, {"page": 0}, {"page_size": 101},
    {"q": ""}, {"q": "x" * 201}, {"location": "x" * 65}, {"mission_id": "bad id!"},
    {"start_time": "2026-12-08T01:00:00", "end_time": "2026-12-08T00:00:00"},
    {"start_time": "2026-12-08T00:00:00+05:30"}, {"start_time": "yesterday"},
])
def test_invalid_registry_queries_are_rejected(analysed: TestClient, params: dict[str, str]) -> None:
    r = analysed.get(f"{API}/evidence", params=params)
    assert r.status_code == 422, params
    assert error_code(r) in ("VALIDATION_ERROR", "INVALID_TIME_RANGE")


def test_registry_of_an_unknown_mission_is_404_not_an_empty_page(analysed: TestClient) -> None:
    r = analysed.get(f"{API}/evidence", params={"mission_id": "NO-SUCH-MISSION"})
    assert r.status_code == 404 and error_code(r) == "MISSION_NOT_FOUND"


# ---------------------------------------------------------------- read-only
def test_read_endpoints_write_nothing(analysed: TestClient, demo_db: str) -> None:
    before = digests(demo_db)
    frame_id = analysed.get(f"{API}/incidents/{I1}").json()["hits"][0]["frame_id"]
    for path in (f"/missions/{DEMO}/analysis", f"/missions/{DEMO}/incidents", f"/incidents/{I1}",
                 f"/incidents/{I1}/review", f"/missions/{DEMO}/events", f"/frames/{frame_id}/evidence",
                 f"/evidence/{I1}", "/evidence/OBS-1", f"/evidence/{DEMO}-I009", "/evidence",
                 f"/evidence?mission_id={DEMO}&q=gate&kind=FRAME&kind=RULE_HIT"):
        analysed.get(API + path)
    assert digests(demo_db) == before


def test_aegis_api_passes_its_bind_address_to_the_app(monkeypatch: pytest.MonkeyPatch) -> None:
    """`aegis-api --host 0.0.0.0` must leave the analysis write out, as AEGIS_API_HOST=0.0.0.0 does."""
    import uvicorn

    from aegis import main

    calls: list[dict[str, Any]] = []
    monkeypatch.setenv("AEGIS_API_HOST", "127.0.0.1")                 # restored after the test
    monkeypatch.setattr(uvicorn, "run", lambda app, **kw: calls.append(kw))
    main.run_api(["--host", "0.0.0.0", "--port", "8123"])
    assert calls == [{"host": "0.0.0.0", "port": 8123, "log_level": calls[0]["log_level"]}]
    assert Settings.from_env().api_host == "0.0.0.0"
