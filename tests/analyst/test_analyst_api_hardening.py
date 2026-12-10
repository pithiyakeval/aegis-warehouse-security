"""The analyst over HTTP with authentication (hardening, 2026-12-10): operator-only access on a
public address, interruption and resumption without re-running tools, and mission isolation."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from aegis.bootstrap.container import build_mission_analysis, build_video_intelligence
from aegis.core.config import Settings
from aegis.core.exceptions import LLMTemporarilyUnavailableError
from aegis.domain.llm import ChatMessage, ChatReply
from aegis.interfaces.api.app import create_app

DEMO = "AEGIS-DEMO-001"
OTHER_FRAME = "AEGIS-SCRIPTED-DAY-F000003"
I_VAN = f"{DEMO}-I001"
OPERATOR = "op_" + "Q1w2E3r4" * 5
READER = "rd_" + "P0o9I8u7" * 5
ASK = f"/api/v1/missions/{DEMO}/analyst/questions"
REMOTE = ("198.51.100.4", 50000)


def auth(key: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {key}"}


@pytest.fixture(scope="module")
def db(tmp_path_factory: pytest.TempPathFactory) -> str:
    path = str(Path(tmp_path_factory.mktemp("analyst-hardening")) / "aegis.db")
    store = build_video_intelligence(Settings(database_path=path))
    try:
        store.load_demo_mission()
        store.load_scripted_mission()
        build_mission_analysis(store).analyse(DEMO)
    finally:
        store.close()
    return path


def client_for(db: str, model: Any) -> TestClient:
    app = create_app(Settings(database_path=db, api_host="0.0.0.0", api_key=OPERATOR, api_read_key=READER))
    app.state.chat_model = model
    return TestClient(app, client=REMOTE)


class Switchable:
    """The scripted model behind a switch: while ``down`` (from request ``fail_from`` on) every
    request fails as a temporary outage, like every provider in the chain being unavailable."""

    def __init__(self, brain: Any, fail_from: int) -> None:
        self.brain, self.fail_from, self.down, self.requests = brain, fail_from, True, 0

    @property
    def name(self) -> str:
        return str(self.brain.name)

    def chat(self, messages: Sequence[ChatMessage], *args: Any, **kwargs: Any) -> ChatReply:
        self.requests += 1
        if self.down and self.requests >= self.fail_from:
            raise LLMTemporarilyUnavailableError("No cloud language model is available.", retry_after=42)
        reply: ChatReply = self.brain.chat(messages, *args, **kwargs)
        return reply

    def status(self) -> Any:
        return self.brain.status()


def van(kit: Any, ids: list[str]) -> str:
    return kit.answer(
        [{"title": "Van", "explanation": "e", "severity": "HIGH", "occurred_at": None, "evidence_ids": ids}]
    )


def test_on_a_public_address_the_analyst_needs_the_operator_key(db: str, kit: Any) -> None:
    model = kit.ScriptedModel([[("get_incident_details", {"incident_id": I_VAN})]], van(kit, [I_VAN]))
    with client_for(db, model) as c:
        assert c.post(ASK, json={"question": "Van?"}).status_code == 401
        assert c.post(ASK, json={"question": "Van?"}, headers=auth(READER)).status_code == 403
        assert c.get("/api/v1/analyst/status", headers=auth(READER)).status_code == 403
        assert c.get("/api/v1/analyst/status", headers=auth(OPERATOR)).status_code == 200
        r = c.post(ASK, json={"question": "Van?"}, headers=auth(OPERATOR))
        assert r.status_code == 200, r.text
        body = r.json()["response"]
        assert body["status"] == "COMPLETE" and body["investigation_id"] and body["simulated"] is True
        assert body["confidence"] <= 0.7 and body["model_confidence"] == 0.8
        assert r.json()["conversation"]["conversation_id"] == body["conversation_id"]


def test_an_interrupted_investigation_is_returned_kept_and_resumed_without_tools(db: str, kit: Any) -> None:
    brain = kit.ScriptedModel([[("search_incidents", {"location": "Gate A"})]], van(kit, [I_VAN]))
    model = Switchable(brain, fail_from=2)  # round 1 asks for a tool; then every model is unavailable
    with client_for(db, model) as c:
        r = c.post(ASK, json={"question": "Van?"}, headers=auth(OPERATOR))
        assert r.status_code == 503 and r.headers["Retry-After"] == "42"
        error = r.json()["error"]
        assert error["code"] == "LLM_UNAVAILABLE" and "was kept as" in error["message"]
        details = error["details"]
        partial = details["partial_response"]
        assert details["resumable"] is True and len(details["investigation_id"]) == 32
        assert [t["tool"] for t in partial["tool_trace"]] == ["get_mission_summary", "search_incidents"]
        assert (
            partial["status"] == "INTERRUPTED" and partial["findings"] == [] and partial["retrieved_evidence"]
        )
        resume = f"/api/v1/missions/{DEMO}/analyst/investigations/{details['investigation_id']}/resume"

        assert c.post(resume, headers=auth(OPERATOR)).status_code == 503  # still down: kept, not lost
        model.down = False
        done = c.post(resume, headers=auth(OPERATOR))
        assert done.status_code == 200, done.text
        response = done.json()["response"]
        assert response["status"] == "COMPLETE" and response["evidence_ids"] == [I_VAN]
        assert [t["tool"] for t in response["tool_trace"]] == ["get_mission_summary", "search_incidents"]
        assert any(n.startswith("Resumed investigation") for n in response["notices"])

        again = c.post(resume, headers=auth(OPERATOR))
        assert again.status_code == 404 and again.json()["error"]["code"] == "INVESTIGATION_NOT_FOUND"
        assert (
            c.post(
                resume.replace(details["investigation_id"], "not-an-id"), headers=auth(OPERATOR)
            ).status_code
            == 422
        )
        assert c.post(resume, headers=auth(READER)).status_code == 403


def test_another_missions_kept_investigation_is_never_resumed(db: str, kit: Any) -> None:
    brain = kit.ScriptedModel([[("search_incidents", {})]], van(kit, [I_VAN]))
    model = Switchable(brain, fail_from=2)
    with client_for(db, model) as c:
        investigation = c.post(ASK, json={"question": "Q"}, headers=auth(OPERATOR)).json()["error"]["details"]
        model.down = False
        kept = investigation["investigation_id"]
        other = f"/api/v1/missions/AEGIS-SCRIPTED-DAY/analyst/investigations/{kept}/resume"
        assert c.post(other, headers=auth(OPERATOR)).status_code == 404


def test_the_analyst_cannot_cite_another_missions_evidence_over_http(db: str, kit: Any) -> None:
    model = kit.ScriptedModel(
        [
            [
                ("get_correlated_evidence", {"evidence_id": OTHER_FRAME}),
                ("search_incidents", {"mission_id": "AEGIS-SCRIPTED-DAY"}),
            ]
        ],
        van(kit, [OTHER_FRAME]),
    )
    with client_for(db, model) as c:
        r = c.post(ASK, json={"question": "Compare with the other mission."}, headers=auth(OPERATOR))
    body = r.json()["response"]
    assert r.status_code == 200 and body["findings"] == [] and body["removed_citations"] == [OTHER_FRAME]
    trace = {t["tool"]: t for t in body["tool_trace"]}
    assert (
        not trace["get_correlated_evidence"]["ok"]
        and "AEGIS-SCRIPTED-DAY" in trace["get_correlated_evidence"]["error"]
    )
    assert not trace["search_incidents"]["ok"] and "fixed to mission" in trace["search_incidents"]["error"]
    assert all(e["evidence_id"].startswith(DEMO) for e in body["retrieved_evidence"])
