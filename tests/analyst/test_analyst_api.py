"""AI analyst API: localhost only, real tools over a real database file, a scripted model."""

from __future__ import annotations

import urllib.error
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from aegis.bootstrap.container import build_mission_analysis, build_video_intelligence
from aegis.core.config import Settings
from aegis.infrastructure.llm import ollama
from aegis.interfaces.api.app import create_app

DEMO = "AEGIS-DEMO-001"
ASK = f"/api/v1/missions/{DEMO}/analyst/questions"
STATUS = "/api/v1/analyst/status"
LOCAL = ("127.0.0.1", 50000)
I_VAN, F_VAN = f"{DEMO}-I001", f"{DEMO}-F012811"


@pytest.fixture(scope="module")
def db(tmp_path_factory: pytest.TempPathFactory) -> str:
    path = str(tmp_path_factory.mktemp("analyst-api") / "aegis.db")
    store = build_video_intelligence(Settings(database_path=path))
    try:
        store.load_demo_mission()
        build_mission_analysis(store).analyse(DEMO)
    finally:
        store.close()
    return path


def client_for(db: str, model: Any = None, client: tuple[str, int] = LOCAL, **settings: Any) -> TestClient:
    app = create_app(Settings(database_path=db, **settings))
    if model is not None:
        app.state.chat_model = model
    return TestClient(app, client=client)


@pytest.fixture
def scripted(kit: Any) -> Any:
    def make(final: Any = None) -> Any:
        finding = {
            "title": "Unknown vehicle at Gate A",
            "explanation": "Van at Gate A.",
            "severity": "HIGH",
            "occurred_at": "2026-12-08T00:37:07",
            "evidence_ids": [I_VAN, F_VAN, f"{DEMO}-F777777"],
        }
        return kit.ScriptedModel(
            [[("get_incident_details", {"incident_id": I_VAN})]],
            final if final is not None else kit.answer([finding]),
        )

    return make


@pytest.fixture
def local(db: str, scripted: Any) -> Iterator[TestClient]:
    with client_for(db, scripted()) as c:
        yield c


def test_status_reports_the_probed_model(local: TestClient) -> None:
    body = local.get(STATUS).json()
    assert body["ready"] is True and body["model"] == "scripted-test-model"
    assert len(body["tools"]) == 9 and (body["max_rounds"], body["max_tool_calls"]) == (4, 8)


def test_status_when_the_analyst_is_disabled(db: str) -> None:
    with client_for(db, llm_provider="none") as c:
        body = c.get(STATUS).json()
    assert (
        body["configured"] is False and body["ready"] is False and "AEGIS_LLM_PROVIDER=none" in body["detail"]
    )


def test_asking_returns_a_validated_answer_and_the_conversation(local: TestClient) -> None:
    r = local.post(ASK, json={"question": "What happened at Gate A?"})
    assert r.status_code == 200, r.text
    response, conversation = r.json()["response"], r.json()["conversation"]
    assert response["findings"][0]["evidence_ids"] == [I_VAN, F_VAN]
    assert response["removed_citations"] == [f"{DEMO}-F777777"]
    assert [t["tool"] for t in response["tool_trace"]] == ["get_mission_summary", "get_incident_details"]
    assert conversation["mission_id"] == DEMO and len(conversation["turns"]) == 1
    assert "X-Request-ID" in r.headers


def test_a_follow_up_sends_the_conversation_back(db: str, scripted: Any, kit: Any) -> None:
    with client_for(db, scripted()) as c:
        conversation = c.post(ASK, json={"question": "What happened at Gate A?"}).json()["conversation"]
    follow = kit.ScriptedModel(
        ["READY", "READY"],
        kit.answer(
            [{"title": "Supporting frame", "explanation": "e", "severity": "HIGH", "evidence_ids": [F_VAN]}]
        ),
    )
    with client_for(db, follow) as c:
        r = c.post(ASK, json={"question": "Which evidence supports that?", "conversation": conversation})
    assert r.status_code == 200 and r.json()["response"]["evidence_ids"] == [F_VAN]
    assert len(r.json()["conversation"]["turns"]) == 2


@pytest.mark.parametrize(
    ("body", "field"),
    [
        ({"question": ""}, "body.question"),
        ({"question": "x" * 1001}, "body.question"),
        ({"question": "q", "sql": "DROP TABLE"}, "body.sql"),
    ],
)
def test_invalid_questions_are_422(local: TestClient, body: dict[str, Any], field: str) -> None:
    r = local.post(ASK, json=body)
    assert r.status_code == 422 and r.json()["error"]["code"] == "VALIDATION_ERROR"
    assert field in {d["field"] for d in r.json()["error"]["details"]}


def test_an_unknown_mission_is_404(local: TestClient) -> None:
    r = local.post("/api/v1/missions/NO-SUCH/analyst/questions", json={"question": "q"})
    assert r.status_code == 404 and r.json()["error"] == {
        "code": "MISSION_NOT_FOUND",
        "message": "Mission NO-SUCH does not exist.",
        "details": None,
    }


def test_a_disabled_model_is_503_not_a_fake_answer(db: str) -> None:
    with client_for(db, llm_provider="none") as c:
        r = c.post(ASK, json={"question": "q"})
    assert r.status_code == 503 and r.headers["Retry-After"] == "5"
    assert (
        r.json()["error"]["code"] == "LLM_UNAVAILABLE"
        and "AEGIS_LLM_PROVIDER=none" in r.json()["error"]["message"]
    )


def test_an_unreachable_model_is_503_with_the_reason(db: str, monkeypatch: pytest.MonkeyPatch) -> None:
    def refused(*args: Any, **kwargs: Any) -> Any:
        raise urllib.error.URLError(ConnectionRefusedError(10061, "connection refused"))

    monkeypatch.setattr(ollama.urllib.request, "urlopen", refused)  # the real adapter, no network
    with client_for(db) as c:
        r = c.post(ASK, json={"question": "q"})
        status = c.get(STATUS).json()
    assert r.status_code == 503 and "not reachable" in r.json()["error"]["message"]
    assert status["configured"] is True and status["reachable"] is False and status["ready"] is False


def test_an_unusable_reply_is_reported_honestly(db: str, scripted: Any) -> None:
    with client_for(db, scripted(final="not json")) as c:
        r = c.post(ASK, json={"question": "q"})
    assert r.status_code == 200
    assert r.json()["response"]["findings"] == [] and r.json()["response"]["confidence"] == 0


def test_other_machines_are_refused(db: str, scripted: Any) -> None:
    with client_for(db, scripted(), client=("203.0.113.9", 4000)) as c:
        for r in (c.get(STATUS), c.post(ASK, json={"question": "q"})):
            assert r.status_code == 403 and r.json()["error"]["code"] == "LOCALHOST_ONLY"


def test_the_routes_do_not_exist_on_a_public_bind(db: str, scripted: Any) -> None:
    with client_for(db, scripted(), api_host="0.0.0.0") as c:
        assert c.post(ASK, json={"question": "q"}).status_code == 404
        assert c.get(STATUS).status_code == 404
        assert "/api/v1/analyst/status" not in c.get("/openapi.json").json()["paths"]


def test_the_analyst_writes_nothing(db: str, scripted: Any) -> None:
    before = Path(db).read_bytes()
    with client_for(db, scripted()) as c:
        assert c.post(ASK, json={"question": "What happened at Gate A?"}).status_code == 200
    assert Path(db).read_bytes() == before
