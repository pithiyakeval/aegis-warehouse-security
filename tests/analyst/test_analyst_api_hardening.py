"""The analyst over HTTP with authentication (hardening, 2026-12-10): operator-only access on a
public address, interruption and resumption without re-running tools, and mission isolation."""

from __future__ import annotations

import logging
from asyncio import CancelledError
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from aegis.application.analyst.recovery import PendingInvestigations
from aegis.bootstrap.container import build_mission_analysis, build_video_intelligence
from aegis.core.config import Settings
from aegis.core.exceptions import LLMTemporarilyUnavailableError
from aegis.domain.llm import ChatMessage, ChatReply
from aegis.infrastructure.llm import groq
from aegis.interfaces.api.app import create_app
from aegis.interfaces.api.security import RateLimiter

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


def lifecycle(caplog: pytest.LogCaptureFixture) -> list[dict[str, Any]]:
    return [vars(r) for r in caplog.records if r.name == "aegis.core.analyst_diagnostics"]


@pytest.mark.parametrize(
    ("invalid", "expected", "retries"),
    [
        (0, "COMPLETE", []),
        (1, "COMPLETE", ["structured_answer"]),
        (3, "NO_VALID_ANSWER", ["structured_answer", "simpler_answer"]),
    ],
)
def test_draft_attempts_and_recovery(
    db: str, kit: Any, caplog: pytest.LogCaptureFixture, invalid: int, expected: str, retries: list[str]
) -> None:
    caplog.set_level(logging.INFO)
    model = kit.ScriptedModel([[("search_incidents", {})]], ["malformed"] * invalid + [van(kit, [I_VAN])])
    with client_for(db, model) as c:
        r = c.post(ASK, json={"question": "private question"}, headers=auth(OPERATOR))
    assert r.status_code == 200
    answer = r.json()["response"]
    assert answer["status"] == expected
    drafts = [call for call in model.calls if call["response_format"]]
    assert len(drafts) == 1 + len(retries)
    assert [bool(d["tools"]) for d in drafts] == [True, True, False][: len(drafts)]
    events = lifecycle(caplog)
    assert events[0]["event"] == "request_accepted"
    assert {e["request_id"] for e in events} == {r.headers["X-Request-ID"]}
    assert {e["investigation_id"] for e in events[1:]} == {answer["investigation_id"]}
    assert [e["stage"] for e in events if e["event"] == "retry"] == retries
    names = [e["event"] for e in events]
    assert names.count("model_started") == names.count("model_completed") == len(model.calls)
    attempts = [
        e["attempt"] for e in events if e["event"] == "model_started" and e["stage"] == "final answer"
    ]
    assert attempts == ([1, 2] if invalid else [1])
    assert names.count("tool_started") == names.count("tool_completed") == 2
    assert names[-1] == ("investigation_completed" if expected == "COMPLETE" else "investigation_failed")
    assert answer["resumable"] == (expected == "NO_VALID_ANSWER")
    for secret in ("private question", OPERATOR, "malformed", I_VAN):
        assert secret not in str(events)


def test_three_overlapping_investigations_are_independent(
    db: str, kit: Any, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO)
    barrier = Barrier(3)

    def overlap(messages: Any) -> Any:
        barrier.wait(timeout=10)
        return [("search_incidents", {})]

    model = kit.ScriptedModel([overlap] * 3, van(kit, [I_VAN]))
    with client_for(db, model) as c, ThreadPoolExecutor(max_workers=3) as pool:
        replies = list(
            pool.map(lambda i: c.post(ASK, json={"question": f"ask {i}"}, headers=auth(OPERATOR)), range(3))
        )
    assert all(r.status_code == 200 for r in replies)
    pairs = {(r.headers["X-Request-ID"], r.json()["response"]["investigation_id"]) for r in replies}
    assert len({i for _, i in pairs}) == len({k for k, _ in pairs}) == 3
    assert {
        (e["request_id"], e["investigation_id"]) for e in lifecycle(caplog) if "investigation_id" in e
    } == pairs
    assert sum(e["event"] == "investigation_completed" for e in lifecycle(caplog)) == 3


def test_two_per_minute_override_and_shared_resume_window(
    db: str, kit: Any, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    from aegis.interfaces.api import app as api

    now = 0.0
    monkeypatch.setattr(api, "RateLimiter", lambda: RateLimiter(clock=lambda: now))
    caplog.set_level(logging.INFO)
    app = create_app(Settings(database_path=db, api_key=OPERATOR, api_analyst_rate_limit_per_minute=2))
    model = app.state.chat_model = kit.ScriptedModel([], kit.answer())
    with TestClient(app, client=REMOTE, headers=auth(OPERATOR)) as c:
        for _ in range(2):
            assert c.post(ASK, json={"question": "ask"}).status_code == 200
        calls = len(model.calls)
        assert c.get("/api/v1/analyst/status").status_code == 200
        resume = ASK.removesuffix("questions") + "investigations/" + "a" * 32 + "/resume"
        for path in (ASK, resume):
            denied = c.post(path, json={"question": "ask"})
            assert denied.status_code == 429 and denied.headers["Retry-After"] == "60"
            assert denied.json()["error"]["code"] == "RATE_LIMITED"
            last = lifecycle(caplog)[-1]
            assert last["bucket"] == "analyst" and last["request_id"] == denied.headers["X-Request-ID"]
        assert len(model.calls) == calls
        now = 60.0
        assert c.post(ASK, json={"question": "ask"}).status_code == 200


@pytest.mark.parametrize("timeout", [True, False])
def test_provider_failure_is_distinct_from_ingress_limit(
    db: str, llm: Any, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch, timeout: bool
) -> None:
    caplog.set_level(logging.INFO)
    failure = TimeoutError() if timeout else llm.http_error(429, "Slow down", retry_after="42")
    http = llm.FakeHTTP(failure)
    monkeypatch.setattr(groq.urllib.request, "urlopen", http)
    with client_for(db, groq.GroqChatModel("private-provider-key", timeout_seconds=7)) as c:
        r = c.post(ASK, json={"question": "ask"}, headers=auth(OPERATOR))
    assert r.status_code == 503 and r.json()["error"]["code"] == "LLM_UNAVAILABLE"
    assert len(http.requests) == 1 and http.requests[0]["timeout"] == 7
    events = lifecycle(caplog)
    assert "private-provider-key" not in str(events)
    assert [e["event"] for e in events[-2:]] == ["model_failed", "investigation_failed"]
    assert any(e["event"] == "timeout" for e in events) == timeout
    assert bool(events[-2].get("rate_limit_hint")) != timeout
    if not timeout:
        assert r.headers["Retry-After"] == "42"


def test_tool_rejection_and_expired_resume(db: str, kit: Any, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO)
    now = 0.0
    model = kit.ScriptedModel([[("private-name", {"private-key": "sensitive"})]], "invalid")
    with client_for(db, model) as c:
        assert isinstance(c.app, FastAPI)
        c.app.state.pending_investigations = PendingInvestigations(clock=lambda: now)
        r = c.post(ASK, json={"question": "ask"}, headers=auth(OPERATOR))
        answer = r.json()["response"]
        assert answer["resumable"] and not answer["tool_trace"][-1]["ok"]
        assert [e["tool"] for e in lifecycle(caplog) if e["event"] == "tool_failed"] == ["unknown"]
        assert all(
            s not in str([vars(r) for r in caplog.records])
            for s in ("private-name", "private-key", "sensitive")
        )
        now = 1800.0
        calls = len(model.calls)
        path = ASK.removesuffix("questions") + "investigations/" + answer["investigation_id"] + "/resume"
        expired = c.post(path, headers=auth(OPERATOR))
        assert expired.status_code == 404 and expired.json()["error"]["code"] == "INVESTIGATION_NOT_FOUND"
        assert len(model.calls) == calls
        last = lifecycle(caplog)[-1]
        assert last["investigation_id"] == answer["investigation_id"]
        assert last["request_id"] == expired.headers["X-Request-ID"] != r.headers["X-Request-ID"]


def test_actual_cancellation_propagates(tools: Any, kit: Any, caplog: pytest.LogCaptureFixture) -> None:
    from aegis.application.analyst import InvestigationAgent

    def cancel(messages: Any) -> str:
        raise CancelledError

    caplog.set_level(logging.INFO)
    with pytest.raises(CancelledError):
        InvestigationAgent(kit.ScriptedModel([cancel]), tools).ask(DEMO, "ask")
    assert [e["event"] for e in lifecycle(caplog)[-2:]] == ["model_cancelled", "investigation_cancelled"]
