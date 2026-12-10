"""scripts/smoke_production.py, run in-process against the real API app (scripted model, SQLite).

The script is what an operator runs against the deployed API, so it is tested here against the
same app: it must pass on a correct deployment, fail on a misconfigured one, never send a write,
and never print the key.
"""

from __future__ import annotations

import importlib.util
import re
import sys
from collections.abc import Callable, Iterator, Sequence
from contextlib import ExitStack
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from aegis.bootstrap.container import build_mission_analysis, build_video_intelligence
from aegis.core.config import Settings
from aegis.core.exceptions import LLMTemporarilyUnavailableError
from aegis.domain.llm import ChatMessage, ChatReply
from aegis.interfaces.api.app import create_app

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "smoke_production.py"
DEMO = "AEGIS-DEMO-001"
I_VAN = f"{DEMO}-I001"
OPERATOR = "op_" + "K7m2Xq9Z" * 5
REMOTE = ("198.51.100.7", 50000)


def load_script() -> Any:
    spec = importlib.util.spec_from_file_location("smoke_production", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclasses resolve annotations through it
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def smoke() -> Any:
    return load_script()


@pytest.fixture(scope="module")
def db(tmp_path_factory: pytest.TempPathFactory) -> str:
    path = str(Path(tmp_path_factory.mktemp("smoke")) / "aegis.db")
    store = build_video_intelligence(Settings(database_path=path))
    try:
        store.load_demo_mission()
        build_mission_analysis(store).analyse(DEMO)
    finally:
        store.close()
    return path


class Recorder:
    """Adapts the script's ``send`` to a TestClient and records every request it makes."""

    def __init__(self, client: TestClient) -> None:
        self.client = client
        self.sent: list[tuple[str, str, dict[str, str]]] = []

    def __call__(
        self, method: str, url: str, headers: dict[str, str], body: bytes | None, timeout: float
    ) -> tuple[int, dict[str, str], bytes]:
        path = url.removeprefix("http://testserver")
        self.sent.append((method, path, dict(headers)))
        response = self.client.request(method, path, headers=headers, content=body)
        return response.status_code, {k.lower(): v for k, v in response.headers.items()}, response.content


@pytest.fixture
def serve() -> Iterator[Callable[..., TestClient]]:
    """Starts apps with their lifespan (the store opens, as in production) and stops them after."""
    with ExitStack() as stack:

        def start(model: Any, **settings: Any) -> TestClient:
            app = create_app(Settings(**({"database_path": settings.pop("db")} | settings)))
            app.state.chat_model = model
            return stack.enter_context(
                TestClient(app, **({"client": REMOTE} if "api_key" in settings else {}))
            )

        yield start


@pytest.fixture
def harness(smoke: Any, db: str, serve: Callable[..., TestClient]) -> Callable[[Any], tuple[Any, Recorder]]:
    def make(model: Any) -> tuple[Any, Recorder]:
        recorder = Recorder(serve(model, db=db, api_host="0.0.0.0", api_key=OPERATOR))
        return smoke.Client("http://testserver", OPERATOR, send=recorder), recorder

    return make


def investigating_model(kit: Any) -> Any:
    """Three questions; the first sends mission_id to search_incidents, as the live model did."""
    final = kit.answer(
        [
            {
                "title": "Van at Gate A",
                "explanation": "Stored incident.",
                "severity": "HIGH",
                "occurred_at": None,
                "evidence_ids": [I_VAN],
            }
        ],
        confidence=0.95,
    )
    steps: list[Any] = [
        [("search_incidents", {"mission_id": DEMO, "min_level": "HIGH"})],
        [("get_incident_details", {"incident_id": I_VAN})],
        "READY",
        [("get_incident_details", {"incident_id": I_VAN})],
        "READY",
        [("get_incident_details", {"incident_id": I_VAN})],
        "READY",
    ]
    return kit.ScriptedModel(steps, final)


def run(smoke: Any, client: Any, **options: Any) -> Any:
    defaults: dict[str, Any] = {
        "mission": DEMO,
        "ask_questions": True,
        "questions": list(smoke.DEFAULT_QUESTIONS),
        "expect_provider": "ollama",
        "sleep": lambda seconds: None,
    }
    return smoke.run(client, **(defaults | options))


def test_a_correct_deployment_passes_every_check(smoke: Any, harness: Any, kit: Any) -> None:
    client, recorder = harness(investigating_model(kit))
    report = run(smoke, client)

    assert report.failed == []
    names = " | ".join(report.passed)
    for check in (
        "readiness",
        "no key is refused",
        "a wrong key is refused",
        "mission is readable",
        "stored analysis exists",
        "analyst model is ready",
        "question 1: status COMPLETE",
        "question 1: no tool-argument schema errors",
        "question 1: every evidence item is described",
        "question 1: confidence calibrated for simulated data",
        "follow-up keeps the conversation ID",
    ):
        assert check in names, check
    asked = [path for method, path, _ in recorder.sent if method == "POST"]
    assert len(asked) == 3  # two questions and one follow-up


def test_it_only_reads_and_asks(smoke: Any, harness: Any, kit: Any) -> None:
    client, recorder = harness(investigating_model(kit))
    run(smoke, client)

    for method, path, _ in recorder.sent:
        assert method == "GET" or re.fullmatch(r"/api/v1/missions/[^/]+/analyst/questions", path), (
            method,
            path,
        )


@pytest.mark.parametrize(
    "path",
    [
        f"/api/v1/missions/{DEMO}/analysis",
        f"/api/v1/missions/{DEMO}/start",
        f"/api/v1/missions/{DEMO}/correlate",
        "/api/v1/missions",
        f"/api/v1/missions/{DEMO}/analyst/questions/../../analysis",
    ],
)
def test_the_client_refuses_any_write_before_sending(smoke: Any, path: str) -> None:
    sent: list[Any] = []
    client = smoke.Client("http://testserver", OPERATOR, send=lambda *a: sent.append(a))
    with pytest.raises(smoke.WriteRefused):
        client.post_analyst(path, {})
    assert sent == []


def test_the_key_is_never_printed(
    smoke: Any, harness: Any, kit: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    client, _ = harness(investigating_model(kit))
    run(smoke, client)
    out = capsys.readouterr()
    assert OPERATOR not in out.out + out.err


def test_an_unauthenticated_deployment_fails(smoke: Any, db: str, serve: Any, kit: Any) -> None:
    """An API without keys on localhost answers everyone: the smoke test must say so."""
    client = smoke.Client(
        "http://testserver", OPERATOR, send=Recorder(serve(investigating_model(kit), db=db))
    )
    report = run(smoke, client, ask_questions=False)
    assert any(line.startswith("no key is refused") for line in report.failed)


def test_a_missing_mission_stops_before_the_analyst(smoke: Any, harness: Any, kit: Any) -> None:
    model = investigating_model(kit)
    client, recorder = harness(model)
    report = run(smoke, client, mission="AEGIS-NOT-THERE")
    assert any(line.startswith("mission is readable") for line in report.failed)
    assert all(method == "GET" for method, _, _ in recorder.sent)
    assert model.calls == []


def test_an_uncalibrated_answer_fails(smoke: Any, kit: Any) -> None:
    report = smoke.Report()
    smoke.check_answer(
        {
            "response": {
                "status": "COMPLETE",
                "simulated": True,
                "confidence": 0.95,
                "confidence_basis": [],
                "findings": [
                    {
                        "evidence_ids": ["E1"],
                        "evidence": [{"evidence_id": "E1", "summary": "Retrieved by a tool."}],
                    }
                ],
                "retrieved_evidence": [],
                "tool_trace": [
                    {
                        "tool": "search_incidents",
                        "ok": False,
                        "error": "mission_id: Extra inputs are not permitted",
                    }
                ],
                "final_answer_provider": None,
            }
        },
        report,
        "q",
    )
    failed = " | ".join(report.failed)
    for check in (
        "no tool-argument schema errors",
        "every evidence item is described",
        "confidence calibrated",
        "confidence basis explained",
        "answering provider recorded",
    ):
        assert check in failed, check


class FailsAtTheFinalAnswerOnce:
    """Every provider is down for the first final answer only, then back."""

    def __init__(self, brain: Any) -> None:
        self.brain, self.failed = brain, False

    @property
    def name(self) -> str:
        return str(self.brain.name)

    def chat(self, messages: Sequence[ChatMessage], *args: Any, **kwargs: Any) -> ChatReply:
        if kwargs.get("response_format") is not None and not self.failed:
            self.failed = True
            raise LLMTemporarilyUnavailableError("No cloud language model is available.", retry_after=42)
        reply: ChatReply = self.brain.chat(messages, *args, **kwargs)
        return reply

    def status(self) -> Any:
        return self.brain.status()


def test_an_interrupted_investigation_is_resumed(smoke: Any, harness: Any, kit: Any) -> None:
    waits: list[float] = []
    client, recorder = harness(FailsAtTheFinalAnswerOnce(investigating_model(kit)))
    report = run(smoke, client, questions=[smoke.DEFAULT_QUESTIONS[0]], sleep=waits.append)

    assert report.failed == []
    assert waits == [42.0]  # the provider's Retry-After, not a guess
    assert any("interrupted investigation resumed" in line for line in report.passed)
    resumes = [p for m, p, _ in recorder.sent if m == "POST" and p.endswith("/resume")]
    assert len(resumes) == 1


@pytest.mark.parametrize(
    "url",
    [
        "http://aegis.example.com",
        "https://aegis.example.com/api/v1",
        "https://user:pw@aegis.example.com",
        "ftp://aegis.example.com",
    ],
)
def test_the_key_is_only_sent_to_an_https_base_url(smoke: Any, url: str) -> None:
    with pytest.raises(SystemExit):
        smoke._base_url(url)


def test_localhost_may_use_http(smoke: Any) -> None:
    assert smoke._base_url("http://127.0.0.1:8000/") == "http://127.0.0.1:8000"


def test_main_needs_a_key_from_the_environment(smoke: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("AEGIS_SMOKE_API_KEY", raising=False)
    monkeypatch.delenv("AEGIS_API_KEY", raising=False)
    with pytest.raises(SystemExit):
        smoke.main(["--base-url", "https://aegis.example.com"])
