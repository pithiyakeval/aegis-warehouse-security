"""scripts/smoke_production.py, run in-process against the real API app (scripted model, SQLite).

The script is what an operator runs against the deployed API, so it is tested here against the
same app: it must pass on a correct deployment, fail on a misconfigured one, never send a write,
and never print the key.
"""

from __future__ import annotations

import ast
import hashlib
import importlib.util
import json
import re
import sys
from collections.abc import Callable, Iterator, Sequence
from contextlib import ExitStack, suppress
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from aegis.application.analyst import MAX_ROUNDS
from aegis.bootstrap.container import build_mission_analysis, build_video_intelligence
from aegis.core.config import Settings
from aegis.core.exceptions import LLMStructuredOutputError, LLMTemporarilyUnavailableError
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


@pytest.fixture(scope="module")
def unanalysed_db(tmp_path_factory: pytest.TempPathFactory) -> str:
    """The demo mission loaded but never analysed: production's state for AEGIS-DEMO-001."""
    path = str(Path(tmp_path_factory.mktemp("smoke_unanalysed")) / "aegis.db")
    store = build_video_intelligence(Settings(database_path=path))
    try:
        store.load_demo_mission()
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
def harness(smoke: Any, db: str, serve: Callable[..., TestClient]) -> Callable[..., tuple[Any, Recorder]]:
    def make(model: Any, database: str | None = None) -> tuple[Any, Recorder]:
        recorder = Recorder(serve(model, db=database or db, api_host="0.0.0.0", api_key=OPERATOR))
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


# ------------------------------------------------------------------ a mission never analysed


def test_an_unanalysed_mission_is_skipped_not_failed(
    smoke: Any, harness: Any, kit: Any, unanalysed_db: str
) -> None:
    client, recorder = harness(investigating_model(kit), database=unanalysed_db)
    report = run(smoke, client, ask_questions=False)

    assert report.failed == []
    assert len(report.skipped) == 1
    assert report.skipped[0].startswith("stored analysis exists: HTTP 404 ANALYSIS_NOT_FOUND")
    assert not any(line.startswith("stored analysis exists") for line in report.passed)
    assert any(line.startswith("incidents are readable: 0 incidents") for line in report.passed)
    assert all(method == "GET" for method, _, _ in recorder.sent)  # it never analyses the mission


def test_require_analysis_fails_an_unanalysed_mission(
    smoke: Any, harness: Any, kit: Any, unanalysed_db: str
) -> None:
    client, recorder = harness(investigating_model(kit), database=unanalysed_db)
    report = run(smoke, client, ask_questions=False, require_analysis=True)

    assert report.skipped == []
    assert "stored analysis exists: HTTP 404 ANALYSIS_NOT_FOUND" in report.failed
    assert all(method == "GET" for method, _, _ in recorder.sent)


def test_require_analysis_passes_an_analysed_mission(smoke: Any, harness: Any, kit: Any) -> None:
    client, _ = harness(investigating_model(kit))
    report = run(smoke, client, ask_questions=False, require_analysis=True)

    assert report.failed == []
    assert report.skipped == []
    assert any(line.startswith("stored analysis exists") for line in report.passed)


def stub(analysis: tuple[int, bytes]) -> Callable[..., tuple[int, dict[str, str], bytes]]:
    """A deployment whose analysis GET answers ``analysis``; nothing else is asked of it."""

    def send(
        method: str, url: str, headers: dict[str, str], body: bytes | None, timeout: float
    ) -> tuple[int, dict[str, str], bytes]:
        assert method == "GET" and url.endswith(f"/missions/{DEMO}/analysis"), (method, url)
        return analysis[0], {"content-type": "application/json"}, analysis[1]

    return send


def error(code: str) -> bytes:
    return f'{{"error": {{"code": "{code}", "message": "m"}}}}'.encode()


@pytest.mark.parametrize("required", [False, True])
@pytest.mark.parametrize(
    "analysis",
    [
        pytest.param((404, error("MISSION_NOT_FOUND")), id="404-other-code"),
        pytest.param((404, error("NOT_FOUND")), id="404-route-missing"),
        pytest.param((404, b"Not Found"), id="404-not-json"),
        pytest.param((404, b""), id="404-empty"),
        pytest.param((410, error("ANALYSIS_NOT_FOUND")), id="410-right-code-wrong-status"),
        pytest.param((503, error("DATABASE_UNAVAILABLE")), id="503-database"),
        pytest.param((500, error("INTERNAL_ERROR")), id="500"),
        pytest.param((401, error("UNAUTHORIZED")), id="401"),
    ],
)
def test_every_other_analysis_response_still_fails(
    smoke: Any, analysis: tuple[int, bytes], required: bool
) -> None:
    report = smoke.Report()
    client = smoke.Client("http://testserver", OPERATOR, send=stub(analysis))
    smoke.check_stored_analysis(client, DEMO, report, required=required)

    assert report.skipped == []
    assert report.passed == []
    assert len(report.failed) == 1
    assert report.failed[0].startswith(f"stored analysis exists: HTTP {analysis[0]}")


@pytest.mark.parametrize(("required", "failed", "skipped"), [(False, 0, 1), (True, 1, 0)])
def test_only_the_exact_not_analysed_response_is_optional(
    smoke: Any, required: bool, failed: int, skipped: int
) -> None:
    report = smoke.Report()
    client = smoke.Client("http://testserver", OPERATOR, send=stub((404, error("ANALYSIS_NOT_FOUND"))))
    smoke.check_stored_analysis(client, DEMO, report, required=required)

    assert (len(report.failed), len(report.skipped), report.passed) == (failed, skipped, [])


@pytest.mark.parametrize(("flags", "exit_code"), [([], 0), (["--require-analysis"], 1)])
def test_main_exit_code_for_an_unanalysed_mission(
    smoke: Any,
    harness: Any,
    kit: Any,
    unanalysed_db: str,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    flags: list[str],
    exit_code: int,
) -> None:
    _, recorder = harness(investigating_model(kit), database=unanalysed_db)
    real = smoke.Client
    # main's base URL only has to pass its https/localhost check; requests go to the in-process app.
    monkeypatch.setattr(
        smoke, "Client", lambda base_url, key, **kw: real("http://testserver", key, send=recorder)
    )
    monkeypatch.setenv("AEGIS_SMOKE_API_KEY", OPERATOR)

    code = smoke.main(["--base-url", "http://localhost:8000", "--expect-provider", "ollama", *flags])

    out = capsys.readouterr().out
    assert code == exit_code
    assert OPERATOR not in out
    if flags:
        assert "1 failed, 0 skipped" in out
        assert "FAILED: stored analysis exists: HTTP 404 ANALYSIS_NOT_FOUND" in out
    else:
        assert "0 failed, 1 skipped" in out
        assert "SKIPPED: stored analysis exists: HTTP 404 ANALYSIS_NOT_FOUND" in out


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


# ================================================================== Phase A: the private report


def main_against(smoke: Any, send: Any, monkeypatch: pytest.MonkeyPatch, *args: str) -> int:
    """``smoke.main`` with its requests sent to an in-process app (or a stub) instead of the network."""
    real = smoke.Client
    monkeypatch.setattr(
        smoke, "Client", lambda base_url, key, **kw: real("http://testserver", key, send=send)
    )
    monkeypatch.setenv("AEGIS_SMOKE_API_KEY", OPERATOR)
    code: int = smoke.main(["--base-url", "http://localhost:8000", "--expect-provider", "ollama", *args])
    return code


class Capturing(Recorder):
    """A Recorder that also keeps every JSON response body (to prove none of it reaches the report)."""

    def __init__(self, client: TestClient) -> None:
        super().__init__(client)
        self.bodies: list[Any] = []

    def __call__(
        self, method: str, url: str, headers: dict[str, str], body: bytes | None, timeout: float
    ) -> tuple[int, dict[str, str], bytes]:
        status, response_headers, raw = super().__call__(method, url, headers, body, timeout)
        with suppress(ValueError):
            self.bodies.append(json.loads(raw))
        return status, response_headers, raw


def strings_in(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [s for v in value.values() for s in strings_in(v)]
    if isinstance(value, list):
        return [s for v in value for s in strings_in(v)]
    return []


def leftovers(directory: Path) -> list[str]:
    return [p.name for p in directory.iterdir() if p.name.startswith(".smoke-report-")]


PRODUCTION_MODEL = "openai/gpt-oss-20b"  # Groq's configured default (aegis.core.config)


def production_named(model: Any) -> Any:
    """The scripted model, named like the production model (its own name is test-only, so the
    report would rightly withhold it)."""
    model.name = PRODUCTION_MODEL
    return model


def test_a_report_of_a_passing_run(
    smoke: Any, harness: Any, kit: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:  # fmt: skip
    _, recorder = harness(production_named(investigating_model(kit)))
    path = tmp_path / "smoke-reports" / "run.json"
    assert main_against(smoke, recorder, monkeypatch, "--ask", "--report", str(path)) == 0

    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["schema_version"] == 1 and data["classification"].startswith("PRIVATE")
    assert data["result"] == {
        "passed": data["result"]["passed"], "failed": 0, "skipped": 0, "notes": data["result"]["notes"],
        "exit_code": 0, "completed": True, "aborted_by": None,
    }  # fmt: skip
    assert data["target"] == {"scheme": "http", "host": "testserver", "port": None}
    assert data["mission"] == DEMO and data["options"]["ask"] is True
    assert data["options"]["custom_questions"] is False and data["options"]["citation_limit"] == 40
    assert [i["label"] for i in data["investigations"]] == ["question 1", "question 2", "follow-up"]
    for investigation in data["investigations"]:
        assert re.fullmatch(r"[0-9a-f]{32}", investigation["investigation_id"])
        assert investigation["status"] == "COMPLETE" and investigation["findings_count"] == 1
        assert investigation["cited_ids"] == [I_VAN] and I_VAN in investigation["retrieved_ids"]
        assert investigation["final_answer_provider"] and investigation["model_calls"]
        assert investigation["confidence"] is not None and investigation["confidence_basis"]
        assert not any("withheld" in line for line in investigation["confidence_basis"])  # all recognised
    assert data["citations"] == [
        {"evidence_id": I_VAN, "status": "VERIFIED", "http_status": 200, "error_code": None,
         "kind": "INCIDENT", "problems": []},
    ]  # fmt: skip
    assert all(r["request_id"] for r in data["requests"])  # each request can be found in the API log
    assert {r["method"] for r in data["requests"]} == {"GET", "POST"}
    assert any(c == {"status": "PASS", "name": "cited evidence matches the stored records",
                     "detail": "1/1 cited IDs verified"} for c in data["checks"])  # fmt: skip
    # Valid operational metadata is kept in full: nothing legitimate is withheld.
    assert smoke.WITHHELD not in json.dumps(data["checks"]) + json.dumps(data["requests"])
    assert {"status": "PASS", "name": "analyst model is ready",
            "detail": f"provider ollama, model {PRODUCTION_MODEL}"} in data["checks"]  # fmt: skip
    assert {"status": "PASS", "name": "question 1: answering provider recorded",
            "detail": PRODUCTION_MODEL} in data["checks"]  # fmt: skip
    assert {"status": "PASS", "name": "question 1: confidence calibrated for simulated data",
            "detail": str(data["investigations"][0]["confidence"])} in data["checks"]  # fmt: skip
    for investigation in data["investigations"]:
        assert investigation["final_answer_provider"] == PRODUCTION_MODEL
        assert investigation["model"] == PRODUCTION_MODEL
        assert re.fullmatch(r"[0-9a-f]{32}", investigation["conversation_id"])
    paths = {r["path"] for r in data["requests"]}
    assert f"/api/v1/evidence/{I_VAN}" in paths and f"/api/v1/missions/{DEMO}/analyst/questions" in paths
    assert all(re.fullmatch(r"[0-9a-f]{32}", r["request_id"]) for r in data["requests"])
    assert leftovers(path.parent) == []
    assert f"REPORT written to {path}" in capsys.readouterr().out


def test_a_report_of_a_failing_run_keeps_the_exit_code(
    smoke: Any, db: str, serve: Any, kit: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    recorder = Recorder(serve(investigating_model(kit), db=db))  # no keys: the API answers everyone
    path = tmp_path / "failed.json"
    assert main_against(smoke, recorder, monkeypatch, "--report", str(path)) == 1

    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["result"]["exit_code"] == 1 and data["result"]["failed"] >= 1
    assert data["result"]["completed"] is True
    assert {"status": "FAIL", "name": "no key is refused", "detail": "HTTP 200"} in data["checks"]


class Unreachable(Exception):
    pass


def test_a_report_is_saved_when_the_run_breaks_part_way(
    smoke: Any, harness: Any, kit: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _, recorder = harness(investigating_model(kit))
    secret_message = "connection reset by db-internal-host-7 SECRET-DETAIL"

    def send(method: str, url: str, *rest: Any) -> Any:
        if method == "POST":  # the service goes away when the analyst is asked
            raise Unreachable(secret_message)
        return recorder(method, url, *rest)

    path = tmp_path / "partial.json"
    with pytest.raises(Unreachable):  # the original exception still surfaces, unchanged
        main_against(smoke, send, monkeypatch, "--ask", "--report", str(path))

    text = path.read_text(encoding="utf-8")
    data = json.loads(text)
    assert data["result"]["completed"] is False and data["result"]["exit_code"] is None
    assert data["result"]["aborted_by"] == "Unreachable"
    assert any(c["name"] == "mission is readable" for c in data["checks"])  # what ran is kept
    assert secret_message not in text and "SECRET-DETAIL" not in text
    assert leftovers(tmp_path) == []


SENTINELS = {
    "answer": "ANSWER-SENTINEL-4b1d",
    "summary": "SUMMARY-SENTINEL-9c2e",
    "title": "TITLE-SENTINEL-7a3f",
    "explanation": "EXPLANATION-SENTINEL-5e8a",
    "recommendation": "RECOMMENDATION-SENTINEL-1f6b",
    "limitation": "LIMITATION-SENTINEL-3d0c",
    "question": "QUESTION-SENTINEL-8e4d: what about Gate A?",
}


def sentinel_model(kit: Any) -> Any:
    final = kit.answer(
        [
            {
                "title": SENTINELS["title"],
                "explanation": SENTINELS["explanation"],
                "severity": "HIGH",
                "occurred_at": None,
                "evidence_ids": [I_VAN, "free text that is not an ID"],
            }
        ],
        answer=SENTINELS["answer"],
        summary=SENTINELS["summary"],
        recommendations=[SENTINELS["recommendation"]],
        limitations=[SENTINELS["limitation"]],
        confidence=0.9,
    )
    steps: list[Any] = []
    for _ in range(2):
        steps += [[("get_incident_details", {"incident_id": I_VAN})], "READY"]
    return kit.ScriptedModel(steps, final)


def test_the_report_holds_no_key_question_answer_or_evidence_text(
    smoke: Any, db: str, serve: Any, kit: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    capturing = Capturing(serve(sentinel_model(kit), db=db, api_host="0.0.0.0", api_key=OPERATOR))
    path = tmp_path / "private.json"
    main_against(
        smoke, capturing, monkeypatch, "--ask", "--question", SENTINELS["question"], "--report", str(path)
    )

    text = path.read_text(encoding="utf-8")
    assert OPERATOR not in text
    assert "K7m2Xq9Z" not in text  # not even a fragment of the key
    assert "Authorization" not in text and f"Bearer {OPERATOR}" not in text
    for name, sentinel in SENTINELS.items():
        assert sentinel not in text, name
    assert "free text that is not an ID" not in text
    # No free text the API returned is copied: evidence summaries, answers, limitations, notices.
    returned = {s for body in capturing.bodies for s in strings_in(body) if len(s) > 24 and " " in s}
    copied = sorted(s for s in returned if s in text)
    assert copied, "the confidence basis is expected in the report"
    for line in copied:  # the only API text kept: recognised confidence-basis sentences
        assert any(pattern.fullmatch(line) for pattern in smoke._BASIS), line
    data = json.loads(text)
    investigation = data["investigations"][0]
    expected = hashlib.sha256(SENTINELS["question"].encode()).hexdigest()[:12]
    assert investigation["question_sha256_12"] == expected and investigation["default_question"] is False
    assert data["options"]["custom_questions"] is True
    assert investigation["removed_citations_count"] == 1 and investigation["removed_citations"] == []


def test_hostile_response_fields_are_withheld(smoke: Any) -> None:
    secret = "SECRET-PROVIDER-DETAIL"
    answer = {
        "response": {
            "investigation_id": "not-hex " + secret,
            "conversation_id": "c0nv-1",
            "status": "COMPLETE; " + secret,
            "resumable": "yes",
            "final_answer_provider": f"groq {secret}",
            "model": f"model with spaces {secret}",
            "model_calls": [
                {"stage": f"round 1 {secret}", "provider": "groq", "model": "m", "duration_ms": "9"}
            ],
            "rounds": True,
            "confidence": float("nan"),
            "confidence_label": "VERY HIGH",
            "confidence_basis": ["The model stated 0.90.", f"Capped at 0.10: {secret}"],
            "findings": [
                {"severity": "HIGH", "severity_basis": secret, "evidence_ids": [I_VAN, secret + " x"]}
            ],
            "evidence_ids": [I_VAN, f"{secret} y"],
            "retrieved_evidence": [{"evidence_id": I_VAN, "summary": secret}],
            "removed_citations": [f"{secret} z", "AEGIS-DEMO-001-I999"],
            "notices": [
                f"No language model produced a valid final answer (groq: {secret}).",
                f"Groq said: {secret}",
                f"gpt could not generate the structured answer ({secret}); a simpler retry from the same "
                "evidence succeeded.",
            ],
        }
    }
    record = smoke.investigation_record(
        "question 1", "q", answer, {"error_code": f"BAD {secret}"}, mission=DEMO
    )
    dumped = json.dumps(record)
    assert secret not in dumped
    withheld = smoke.WITHHELD
    assert record["investigation_id"] == withheld and record["conversation_id"] == withheld  # not uuid hex
    assert record["status"] == withheld and record["resumable"] is False and record["rounds"] is None
    assert record["confidence"] is None and record["confidence_label"] == withheld
    assert record["final_answer_provider"] == withheld and record["model"] == withheld
    assert record["error_code"] == withheld
    assert record["confidence_basis"] == ["The model stated 0.90.", "[withheld: unrecognised basis line]"]
    assert record["model_calls"] == [
        {"stage": withheld, "provider": "groq", "model": withheld, "duration_ms": None}
    ]
    assert record["findings"] == [{"severity": "HIGH", "severity_basis": withheld, "evidence_ids": [I_VAN]}]
    assert record["cited_ids"] == [I_VAN] and record["removed_citations"] == ["AEGIS-DEMO-001-I999"]
    assert record["removed_citations_count"] == 2
    assert [n["code"] for n in record["notices"]] == ["NO_VALID_ANSWER", "OTHER", "OTHER"]


# Plain words, no punctuation: each passes a character-set filter, none is a known value.
PLAIN = {
    "request_id": "Requestsecret",
    "auth_code": "SECRETCODE",
    "analysis_code": "ANALYSISSECRET",
    "provider": "hunter",
    "model": "passwordvault",
    "fallback": "smuggledprovider",
    "status": "Covertstatus",
    "confidence": "Secretnumber",
    "label": "Hiddenlabel",
    "answerer": "Privateprovider",
    "conversation": "Privatethread",
    "investigation": "Unhexedinvestigation",
    "stage": "Stagesecret",
    "call_provider": "Providersecret",
    "call_model": "Modelsecret",
    "severity": "Severesecret",
    "basis": "Basissecret",
    "cited": "Topsecret",
    "removed": "Leakedword",
    "switch": "Smuggled",
    "provider_error": "Exfiltrated",
    "kind": "Kindsecret",
    "evidence_mission": "Missionsecret",
    "lookup_code": "NOTFOUNDSECRET",
}


def plain_word_server(method: str, url: str, headers: dict[str, str], body: bytes | None,
                      timeout: float) -> tuple[int, dict[str, str], bytes]:  # fmt: skip
    """A deployment that answers every request with plain words where codes, IDs, providers and
    models belong."""
    path = url.removeprefix("http://testserver")
    reply_headers = {
        "x-request-id": PLAIN["request_id"], "x-content-type-options": "nosniff",
        "x-frame-options": "DENY", "content-security-policy": "default-src 'none'",
        "www-authenticate": "Bearer",
    }  # fmt: skip
    keyed = headers.get("Authorization") == f"Bearer {OPERATOR}"
    m = f"/api/v1/missions/{DEMO}"
    payload: Any
    if path == "/api/v1/health/live":
        status, payload = 200, {"status": "ok"}
    elif path == "/api/v1/health":
        status, payload = 200, {"status": "ok", "database": {"status": "available", "persistent": True}}
    elif path == m and not keyed:
        status, payload = 401, {"error": {"code": PLAIN["auth_code"]}}
    elif path == m:
        status, payload = 200, {"mission_id": DEMO, "simulated": True}
    elif path == f"{m}/analysis":
        status, payload = 503, {"error": {"code": PLAIN["analysis_code"]}}
    elif path.startswith(f"{m}/incidents"):
        status, payload = 200, {"items": []}
    elif path == "/api/v1/analyst/status":
        status, payload = 200, {
            "ready": True, "provider": PLAIN["provider"], "model": PLAIN["model"],
            "fallback": {"configured": True, "provider": PLAIN["fallback"], "ready": True},
        }  # fmt: skip
    elif path == f"{m}/analyst/questions":
        evidence = [
            {"evidence_id": i, "kind": "INCIDENT", "summary": "Described", "occurred_at": None}
            for i in (PLAIN["cited"], I_VAN)
        ]
        response = {
            "status": PLAIN["status"], "simulated": True, "confidence": PLAIN["confidence"],
            "confidence_label": PLAIN["label"], "model_confidence": PLAIN["confidence"],
            "confidence_basis": [PLAIN["basis"]], "final_answer_provider": PLAIN["answerer"],
            "model": PLAIN["model"], "conversation_id": PLAIN["conversation"],
            "investigation_id": PLAIN["investigation"], "tool_trace": [],
            "model_calls": [{"stage": PLAIN["stage"], "provider": PLAIN["call_provider"],
                             "model": PLAIN["call_model"], "duration_ms": 5}],
            "findings": [{"severity": PLAIN["severity"], "severity_basis": PLAIN["basis"],
                          "evidence_ids": [PLAIN["cited"], I_VAN], "evidence": evidence,
                          "occurred_at": None}],
            "evidence_ids": [PLAIN["cited"], I_VAN], "retrieved_evidence": evidence,
            "removed_citations": [PLAIN["removed"]],
            "notices": [
                f"Groq rate limit reached. Continuing investigation with {PLAIN['switch']}.",
                f"x could not generate the structured answer (error code {PLAIN['provider_error']}); "
                "a simpler retry from the same evidence succeeded.",
            ],
        }  # fmt: skip
        conversation = {"conversation_id": PLAIN["conversation"]}
        status, payload = 200, {"response": response, "conversation": conversation}
    elif path == f"/api/v1/evidence/{PLAIN['cited']}":
        status, payload = 200, {"evidence_id": PLAIN["cited"], "kind": PLAIN["kind"],
                                "mission_id": PLAIN["evidence_mission"], "record": {}}  # fmt: skip
    elif path == f"/api/v1/evidence/{I_VAN}":
        status, payload = 404, {"error": {"code": PLAIN["lookup_code"]}}
    else:
        raise AssertionError(f"unexpected request {method} {path}")
    return status, reply_headers, json.dumps(payload).encode()


def test_plain_words_from_the_server_never_reach_the_report(
    smoke: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    path = tmp_path / "hostile.json"
    assert main_against(smoke, plain_word_server, monkeypatch, "--ask", "--report", str(path)) == 1

    text = path.read_text(encoding="utf-8")
    for field_name, word in PLAIN.items():
        assert word.lower() not in text.lower(), field_name
    data = json.loads(text)
    withheld = smoke.WITHHELD
    checks = {(c["status"], c["name"]): c["detail"] for c in data["checks"]}
    assert checks[("PASS", "analyst model is ready")] == withheld  # "provider hunter, model ..."
    assert checks[("PASS", "fallback provider is configured")] == withheld
    assert checks[("FAIL", "stored analysis exists")] == withheld  # "HTTP 503 ANALYSISSECRET"
    assert checks[("FAIL", "question 1: status COMPLETE")] == withheld
    assert checks[("FAIL", "question 1: confidence calibrated for simulated data")] == withheld
    assert checks[("PASS", "question 1: answering provider recorded")] == withheld
    assert ("FAIL", withheld) in checks  # "citation Topsecret matches its stored record"
    assert checks[("FAIL", f"citation {I_VAN} matches its stored record")] == "NOT_RESOLVED"
    assert {r["request_id"] for r in data["requests"]} == {withheld}
    assert {r["error_code"] for r in data["requests"]} <= {None, withheld}
    assert f"/api/v1/evidence/{I_VAN}" in {r["path"] for r in data["requests"]}
    assert withheld in {r["path"] for r in data["requests"]}  # /api/v1/evidence/Topsecret
    investigation = data["investigations"][0]
    assert investigation["cited_ids"] == [I_VAN] and investigation["removed_citations"] == []
    assert investigation["notices"] == [
        {"code": "PROVIDER_SWITCH", "to_provider": withheld, "reason": "RATE_LIMIT"},
        {"code": "SIMPLER_RETRY_SUCCEEDED", "error_code": withheld},
    ]
    assert [c["evidence_id"] for c in data["citations"]] == [withheld, I_VAN]
    assert data["citations"][0]["kind"] == withheld and data["citations"][1]["error_code"] == withheld


@pytest.mark.parametrize(
    ("kind", "value", "kept"),
    [
        ("name", "liveness", True),
        ("name", "active provider is groq", True),
        ("name", "active provider is hunter", False),
        ("name", f"citation {I_VAN} matches its stored record", True),
        ("name", f"citation {DEMO}-F012811-H01 matches its stored record", True),
        ("name", "citation Topsecret matches its stored record", False),
        ("name", "citation OTHERMISSION-I001 matches its stored record", False),
        ("name", "question 2: status COMPLETE", True),
        ("name", "Password: status COMPLETE", False),
        ("name", "Password", False),
        ("detail", "", True),
        ("detail", "HTTP 404 ANALYSIS_NOT_FOUND", True),
        ("detail", "HTTP 404 HTTP_418", True),
        ("detail", "HTTP 503 SECRETCODE", False),
        ("detail", "HTTP 200 in 0.4s", True),
        ("detail", "provider groq, model openai/gpt-oss-20b", True),
        ("detail", "provider gemini, model gemini-2.5-flash-lite", True),
        ("detail", "provider groq, model llama-3.3-70b-versatile", True),
        ("detail", "provider ollama, model ministral-3:3b", True),
        ("detail", "provider hunter, model openai/gpt-oss-20b", False),
        ("detail", "provider groq, model passwordvault", False),
        ("detail", "provider groq, model gemini-2.5-flash-password", False),
        ("detail", "gemini, ready=True", True),
        ("detail", "smuggled, ready=True", False),
        ("detail", "COMPLETE", True),
        ("detail", "Covertstatus", False),
        ("detail", "0.35000000000000003", True),
        ("detail", "Secretnumber", False),
        ("detail", "label MODERATE, model said 0.9", True),
        ("detail", "label Hidden, model said 0.9", False),
        ("detail", "openai/gpt-oss-20b", True),
        ("detail", "groq", True),
        ("detail", "Privateprovider", False),
        ("detail", "KIND_MISMATCH, TIME_MISMATCH", True),
        ("detail", "KIND_MISMATCH, Leaked", False),
        ("detail", "1/2 cited IDs verified", True),
        ("detail", "HTTP 404 ANALYSIS_NOT_FOUND: " + "the mission was never analysed. Analysis is a "
                   "separate, approved write; pass --require-analysis to treat this as a failure", True),
        ("detail", "Password", False),
        ("detail", "password123", False),
    ],
)  # fmt: skip
def test_check_text_is_kept_only_if_the_script_wrote_it(
    smoke: Any, kind: str, value: str, kept: bool
) -> None:
    allow = smoke.allowlist(DEMO)
    patterns = allow.names if kind == "name" else allow.details
    assert allow.text(value, patterns) == (value if kept else smoke.WITHHELD)


def test_request_paths_are_kept_only_in_the_scripts_own_shapes(smoke: Any) -> None:
    allow = smoke.allowlist(DEMO)
    kept = [
        "/api/v1/health", "/api/v1/health/live", "/api/v1/analyst/status", f"/api/v1/missions/{DEMO}",
        f"/api/v1/missions/{DEMO}/analysis", f"/api/v1/missions/{DEMO}/incidents?page_size=100",
        f"/api/v1/missions/{DEMO}/analyst/questions",
        f"/api/v1/missions/{DEMO}/analyst/investigations/{'a' * 32}/resume",
        f"/api/v1/evidence/{I_VAN}", f"/api/v1/evidence/{DEMO}", "/api/v1/evidence/AUD-7",
    ]  # fmt: skip
    for path in kept:
        assert allow.text(path, (allow.path,)) == path
    for path in [
        "/api/v1/evidence/Topsecret", "/api/v1/missions/Password", "/api/v1/evidence/OBS-1",
        f"/api/v1/missions/{DEMO}/analyst/investigations/Unhexed/resume", "/api/v1/secret",
    ]:  # fmt: skip
        assert allow.text(path, (allow.path,)) == smoke.WITHHELD, path


def test_every_check_name_the_script_writes_is_allowlisted(smoke: Any) -> None:
    """A drift guard: each ``report.check`` / ``report.skip`` name in the script, with its
    placeholders, is one of ``CHECK_NAMES``, and every template is still used."""
    tree = ast.parse(SCRIPT.read_text(encoding="utf-8"))
    assigned = {  # e.g. ``name = "cited evidence matches the stored records"``
        node.targets[0].id: node.value.value
        for node in ast.walk(tree)
        if isinstance(node, ast.Assign) and len(node.targets) == 1
        and isinstance(node.targets[0], ast.Name) and isinstance(node.value, ast.Constant)
        and isinstance(node.value.value, str)
    }  # fmt: skip
    written: set[str] = set()
    for node in ast.walk(tree):
        if not (
            isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
            and node.func.attr in ("check", "skip") and isinstance(node.func.value, ast.Name)
            and node.func.value.id == "report"
        ):  # fmt: skip
            continue
        name = node.args[1 if node.func.attr == "check" else 0]
        if isinstance(name, ast.Constant):
            written.add(name.value)
        elif isinstance(name, ast.Name):
            written.add(assigned[name.id])
        else:
            assert isinstance(name, ast.JoinedStr), ast.unparse(name)
            written.add("".join(
                p.value if isinstance(p, ast.Constant) else "{}" for p in name.values
            ))  # fmt: skip
    templates = {re.sub(r"\{\w+\}", "{}", t) for t in smoke.CHECK_NAMES}
    assert written == templates


@pytest.mark.parametrize(
    ("notice", "expected"),
    [
        (
            "openai/gpt-oss-20b could not generate the structured answer (error code tool_use_failed); "
            "a simpler retry from the same evidence succeeded.",
            {"code": "SIMPLER_RETRY_SUCCEEDED", "error_code": "tool_use_failed"},
        ),
        (
            "openai/gpt-oss-20b could not generate the structured answer (structured output failed), also on "
            "a simpler retry; gemini-2.5-flash wrote the final answer from the same retrieved evidence. No "
            "tool was run again.",
            {"code": "FINALIZER_WROTE_ANSWER", "error_code": None, "finalizer": "gemini-2.5-flash"},
        ),
        (  # B2/D2: two invalid replies, then the simpler retry worked
            "openai/gpt-oss-20b could not generate the structured answer (invalid answer); "
            "a simpler retry from the same evidence succeeded.",
            {"code": "SIMPLER_RETRY_SUCCEEDED", "error_code": None},
        ),
        (  # B2/D3: an unusable reply, then the simpler retry worked
            "openai/gpt-oss-20b could not generate the structured answer (unusable reply); "
            "a simpler retry from the same evidence succeeded.",
            {"code": "SIMPLER_RETRY_SUCCEEDED", "error_code": None},
        ),
        (  # B2/D3: a permanent configuration error: no answer, and no other model was used
            "No language model produced a valid final answer (openai/gpt-oss-20b: model unavailable). This "
            "is a configuration problem (for example a rejected key or a missing model), so no other model "
            "was used. Nothing was invented: the retrieved evidence is listed in the tool trace.",
            {"code": "NO_VALID_ANSWER"},
        ),
        (  # an unknown reason phrase is not recognised
            "openai/gpt-oss-20b could not generate the structured answer (Groq said: secret); "
            "a simpler retry from the same evidence succeeded.",
            {"code": "OTHER"},
        ),
        (
            "Resumed investigation " + "a" * 32 + ": the final answer was written from the evidence "
            "retrieved before the interruption. No tool was run again.",
            {"code": "RESUMED", "investigation_id": "a" * 32},
        ),
        (
            "Groq rate limit reached. Continuing investigation with Gemini.",
            {"code": "PROVIDER_SWITCH", "to_provider": "gemini", "reason": "RATE_LIMIT"},
        ),
        (
            "Groq is cooling down (40 s left). Continuing investigation with Gemini.",
            {"code": "PROVIDER_SWITCH", "to_provider": "gemini", "reason": "COOLDOWN"},
        ),
        ("Anything else a provider might say.", {"code": "OTHER"}),
        (None, {"code": "OTHER"}),
    ],
)
def test_notices_become_codes(smoke: Any, notice: Any, expected: dict[str, Any]) -> None:
    assert smoke.notice_code(notice) == expected


class FailsStructuredOnce:
    """The first structured final answer cannot be generated (as Groq's tool_use_failed), then works."""

    def __init__(self, brain: Any) -> None:
        self.brain, self.failed = brain, False

    @property
    def name(self) -> str:
        return str(self.brain.name)

    def chat(self, messages: Sequence[ChatMessage], *args: Any, **kwargs: Any) -> ChatReply:
        if kwargs.get("response_format") is not None and not self.failed:
            self.failed = True
            raise LLMStructuredOutputError("could not generate", code="tool_use_failed")
        reply: ChatReply = self.brain.chat(messages, *args, **kwargs)
        return reply

    def status(self) -> Any:
        return self.brain.status()


def test_the_agents_own_simpler_retry_notice_is_recognised(smoke: Any, harness: Any, kit: Any) -> None:
    client, _ = harness(FailsStructuredOnce(investigating_model(kit)))
    report = run(smoke, client, questions=[smoke.DEFAULT_QUESTIONS[0]])
    assert report.failed == []
    notices = report.investigations[0]["notices"]
    assert {"code": "SIMPLER_RETRY_SUCCEEDED", "error_code": "tool_use_failed"} in notices


def test_a_round_limited_investigation_is_flagged_without_copying_its_text(
    smoke: Any, harness: Any, kit: Any
) -> None:
    """B2/D4: the report says yes/no; the limitation text itself is never copied."""
    endless = [[("get_incident_details", {"incident_id": I_VAN})]] + [
        [("search_frames", {"query": f"word{n}"})] for n in range(MAX_ROUNDS - 1)
    ]
    client, _ = harness(kit.ScriptedModel(endless, investigating_model(kit).finals[0]))
    report = run(smoke, client, questions=[smoke.DEFAULT_QUESTIONS[0]])
    record = report.investigations[0]
    assert record["answered"] and record["status"] == "COMPLETE" and record["rounds"] == MAX_ROUNDS
    assert record["round_limit_reached"] is True
    # the existing incomplete-investigation cap applies, and its reason is recognised, not withheld
    assert record["confidence"] == 0.6
    assert (
        "Capped at 0.60: The investigation was incomplete (tool budget or round limit reached, "
        "interrupted, or a tool call failed and was not recovered)." in record["confidence_basis"]
    )
    assert "[withheld: unrecognised basis line]" not in record["confidence_basis"]
    assert "reached its round limit" not in json.dumps(report.investigations)  # the note is not copied


def test_an_investigation_that_finished_early_is_not_flagged(smoke: Any, harness: Any, kit: Any) -> None:
    client, _ = harness(investigating_model(kit))
    report = run(smoke, client, questions=[smoke.DEFAULT_QUESTIONS[0]])
    record = report.investigations[0]
    assert record["round_limit_reached"] is False
    assert not any("incomplete" in line for line in record["confidence_basis"])


@pytest.mark.parametrize("limitations", [None, "not a list", [42, None], ["Something else."]])
def test_round_limit_reached_is_false_for_anything_else(smoke: Any, limitations: Any) -> None:
    answer = {"response": {"status": "COMPLETE", "limitations": limitations}}
    record = smoke.investigation_record("question 1", "q", answer, {}, mission=DEMO)
    assert record["round_limit_reached"] is False


def test_the_round_limit_prefix_is_still_the_agents_own() -> None:
    """A drift guard: if the agent rewords its round-limit note, the report would never flag it."""
    from aegis.application.analyst.agent import ROUND_LIMIT_NOTE

    assert ROUND_LIMIT_NOTE.format(rounds=MAX_ROUNDS).startswith(load_script().ROUND_LIMIT_PREFIX)


def test_the_recognised_basis_reasons_are_still_the_agents_own() -> None:
    """A drift guard: if the agent rewords a ceiling reason, the report would withhold it."""
    smoke = load_script()
    agent = SCRIPT.parents[1] / "src" / "aegis" / "application" / "analyst" / "agent.py"
    constants = {n.value for n in ast.walk(ast.parse(agent.read_text(encoding="utf-8")))
                 if isinstance(n, ast.Constant) and isinstance(n.value, str)}  # fmt: skip
    for reason in smoke.BASIS_REASONS:
        assert reason in constants, reason


# ------------------------------------------------------------------ never overwrite, always atomic


def test_an_existing_report_file_is_refused_before_any_request(
    smoke: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    path = tmp_path / "kept.json"
    path.write_text("operator's earlier report", encoding="utf-8")
    sent: list[Any] = []
    with pytest.raises(SystemExit, match="already exists"):
        main_against(smoke, lambda *a: sent.append(a), monkeypatch, "--report", str(path))
    assert sent == [] and path.read_text(encoding="utf-8") == "operator's earlier report"


def test_a_report_path_must_be_a_json_file(
    smoke: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    with pytest.raises(SystemExit, match=r"\.json"):
        main_against(smoke, lambda *a: None, monkeypatch, "--report", str(tmp_path / "run.py"))


def test_a_report_that_appears_during_the_run_is_not_overwritten(
    smoke: Any, harness: Any, kit: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:  # fmt: skip
    _, recorder = harness(investigating_model(kit))
    path = tmp_path / "race.json"

    def send(*args: Any) -> Any:
        if not path.exists():
            path.write_text("written by someone else", encoding="utf-8")
        return recorder(*args)

    assert main_against(smoke, send, monkeypatch, "--report", str(path)) == 1  # the run itself passed
    assert path.read_text(encoding="utf-8") == "written by someone else"
    assert "REPORT NOT WRITTEN" in capsys.readouterr().out and leftovers(tmp_path) == []


def test_write_report_is_atomic_and_leaves_nothing_behind(smoke: Any, tmp_path: Path) -> None:
    path = tmp_path / "nested" / "ok.json"
    smoke.write_report(path, {"schema_version": 1, "items": list(range(5))})
    assert json.loads(path.read_text(encoding="utf-8")) == {"schema_version": 1, "items": [0, 1, 2, 3, 4]}
    assert leftovers(path.parent) == []

    with pytest.raises(FileExistsError):
        smoke.write_report(path, {"schema_version": 2})
    assert json.loads(path.read_text(encoding="utf-8"))["schema_version"] == 1
    assert leftovers(path.parent) == []

    broken = tmp_path / "broken.json"
    with pytest.raises(ValueError):  # not serialisable: nothing is written at all
        smoke.write_report(broken, {"confidence": float("nan")})
    assert not broken.exists() and leftovers(tmp_path) == []


def test_without_report_nothing_is_written(
    smoke: Any, harness: Any, kit: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:  # fmt: skip
    _, recorder = harness(investigating_model(kit))
    monkeypatch.chdir(tmp_path)
    assert main_against(smoke, recorder, monkeypatch) == 0
    assert list(tmp_path.iterdir()) == [] and "REPORT" not in capsys.readouterr().out


def test_smoke_reports_are_git_ignored() -> None:
    gitignore = SCRIPT.parents[1] / ".gitignore"
    assert "smoke-reports/" in gitignore.read_text(encoding="utf-8").splitlines()


# ------------------------------------------------------------------ citation verification

STORED_TIME = "2026-12-01T02:10:00"
FALLBACK_SUMMARY = "A stored record returned by a tool; its details could not be read back."


def citing(
    *ids: str,
    kind: str = "INCIDENT",
    level: str | None = "HIGH",
    when: str | None = STORED_TIME,
    summary: str = "Incident at Gate A",
    finding_time: str | None = None,
) -> dict[str, Any]:
    """An analyst answer whose one finding cites ``ids``, each described as ``kind``/``level``/``when``."""
    details = {"level": level} if level else {}
    evidence = [
        {"evidence_id": i, "kind": kind, "occurred_at": when, "summary": summary, "details": details}
        for i in ids
    ]
    finding = {"evidence_ids": list(ids), "evidence": evidence, "occurred_at": finding_time}
    return {"response": {"findings": [finding], "retrieved_evidence": evidence}}


def stored(evidence_id: str, /, **overrides: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "evidence_id": evidence_id,
        "kind": "INCIDENT",
        "scope": "PERSISTED",
        "mission_id": DEMO,
        "record": {"incident_id": evidence_id, "level": 3, "opened_at": STORED_TIME, "title": "x"},
        "refs": [],
        "provenance": None,
    }
    record = overrides.pop("record", None)
    body.update(overrides)
    if record is not None:
        body["record"] = body["record"] | record
    return body


class EvidenceStub:
    """A deployment that only answers GET /api/v1/evidence/{id}, from a dict, and counts requests."""

    def __init__(self, bodies: dict[str, tuple[int, dict[str, Any]]] | None = None) -> None:
        self.bodies = bodies or {}
        self.sent: list[tuple[str, str]] = []

    def __call__(
        self, method: str, url: str, headers: dict[str, str], body: bytes | None, timeout: float
    ) -> tuple[int, dict[str, str], bytes]:
        path = url.removeprefix("http://testserver")
        self.sent.append((method, path))
        assert method == "GET" and body is None, (method, path)
        assert path.startswith("/api/v1/evidence/"), path
        evidence_id = path.removeprefix("/api/v1/evidence/")
        status, payload = self.bodies.get(evidence_id) or (200, stored(evidence_id))
        return status, {"x-request-id": "r" * 32}, json.dumps(payload).encode()


def verify(smoke: Any, stub: EvidenceStub, *answers: dict[str, Any], limit: int | None = None) -> Any:
    report = smoke.Report()
    client = smoke.Client("http://testserver", OPERATOR, send=stub)
    labelled = [(f"question {n}", a) for n, a in enumerate(answers, 1)]
    kwargs = {} if limit is None else {"limit": limit}
    smoke.verify_citations(client, DEMO, labelled, report, **kwargs)
    return report


def test_matching_citations_are_verified(smoke: Any) -> None:
    stub = EvidenceStub()
    report = verify(smoke, stub, citing(I_VAN), citing(I_VAN, finding_time=STORED_TIME))  # cited twice
    assert report.failed == [] and stub.sent == [("GET", f"/api/v1/evidence/{I_VAN}")]  # one lookup
    assert report.passed == ["cited evidence matches the stored records: 1/1 cited IDs verified"]
    assert report.citations[0]["status"] == "VERIFIED" and report.citations[0]["kind"] == "INCIDENT"


@pytest.mark.parametrize(
    ("answer", "reply", "problem"),
    [
        pytest.param(citing(I_VAN), (200, stored(I_VAN, mission_id="OTHER-MISSION")), "MISSION_MISMATCH",
                     id="other-mission"),
        pytest.param(citing(I_VAN), (200, stored(I_VAN, kind="FRAME")), "KIND_MISMATCH", id="kind"),
        pytest.param(citing(I_VAN), (200, stored(I_VAN, record={"level": 4})), "LEVEL_MISMATCH", id="level"),
        pytest.param(citing(I_VAN, when="2026-12-01T09:00:00"), (200, stored(I_VAN)), "TIME_MISMATCH",
                     id="time"),
        pytest.param(citing(I_VAN), (200, stored(I_VAN, evidence_id=f"{DEMO}-I002")), "ID_MISMATCH",
                     id="other-id"),
        pytest.param(citing(I_VAN), (404, {"error": {"code": "EVIDENCE_NOT_FOUND", "message": "m"}}),
                     "NOT_RESOLVED", id="404"),
        pytest.param(citing(I_VAN), (409, {"error": {"code": "AMBIGUOUS_EVIDENCE_ID", "message": "m"}}),
                     "NOT_RESOLVED", id="409"),
        pytest.param(citing(I_VAN), (503, {"error": {"code": "DATABASE_UNAVAILABLE", "message": "m"}}),
                     "NOT_RESOLVED", id="503"),
        pytest.param(citing(I_VAN, summary="Retrieved by a tool."), (200, stored(I_VAN)), "NOT_DESCRIBED",
                     id="generic-summary"),
        pytest.param(citing(I_VAN, summary=FALLBACK_SUMMARY), (200, stored(I_VAN)), "NOT_DESCRIBED",
                     id="fallback"),
    ],
)  # fmt: skip
def test_a_citation_that_does_not_match_its_stored_record_fails(
    smoke: Any, answer: dict[str, Any], reply: tuple[int, dict[str, Any]], problem: str
) -> None:
    report = verify(smoke, EvidenceStub({I_VAN: reply}), answer)
    assert report.citations[0]["status"] == "FAILED" and problem in report.citations[0]["problems"]
    assert f"citation {I_VAN} matches its stored record: {problem}" in " | ".join(report.failed)
    assert "cited evidence matches the stored records: 0/1 cited IDs verified" in report.failed


def test_a_stored_level_number_matches_its_name(smoke: Any) -> None:
    for level, name in [(1, "LOW"), (2, "MEDIUM"), (3, "HIGH"), (4, "CRITICAL")]:
        report = verify(smoke, EvidenceStub({I_VAN: (200, stored(I_VAN, record={"level": level}))}),
                        citing(I_VAN, level=name))  # fmt: skip
        assert report.failed == [], name


def test_a_findings_time_must_be_held_by_its_cited_records(smoke: Any) -> None:
    report = verify(smoke, EvidenceStub(), citing(I_VAN, when=None, finding_time="2026-12-01T05:00:00"))
    assert "question 1: a finding's time is held by its cited records: TIME_MISMATCH" in report.failed


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("2026-12-01T02:10:00", "local 2026-12-01T02:10:00"),  # naive: site-local, as written
        ("2026-12-01 02:10:00.999", "local 2026-12-01T02:10:00"),  # seconds precision
        ("2026-12-01T02:10:00Z", "utc 2026-12-01T02:10:00"),
        ("2026-12-01T02:10:00+00:00", "utc 2026-12-01T02:10:00"),
        ("2026-12-01T03:10:00+01:00", "utc 2026-12-01T02:10:00"),  # the same instant
        ("2026-11-30T21:10:00-05:00", "utc 2026-12-01T02:10:00"),  # also across midnight
        ("2026-12-01T02:10:00+01:00", "utc 2026-12-01T01:10:00"),  # another instant
        ("yesterday", None),
        ("2026-13-01T00:00:00", None),
        ("2026-12-01T25:00:00", None),
        ("", None),
        ("   ", None),
        (1733019000, None),
        (None, None),
        # At Python's datetime boundaries (year 1 to 9999):
        ("0001-01-01T01:00:00+01:00", "utc 0001-01-01T00:00:00"),  # exactly the first instant
        ("9999-12-31T22:59:59-01:00", "utc 9999-12-31T23:59:59"),  # exactly the last instant
        ("0001-01-01T00:00:00Z", "utc 0001-01-01T00:00:00"),
        ("0001-01-01T00:00:00", "local 0001-01-01T00:00:00"),  # naive: never converted
        ("9999-12-31T23:59:59", "local 9999-12-31T23:59:59"),
        ("0001-01-01T00:00:00+01:00", None),  # before year 1 in UTC: OverflowError
        ("9999-12-31T23:59:59-01:00", None),  # after year 9999 in UTC: OverflowError
        ("0001-01-01T00:00:00+23:59", None),
    ],
)
def test_times_are_normalised(smoke: Any, value: Any, expected: str | None) -> None:
    assert smoke._norm_time(value) == expected


@pytest.mark.parametrize("claimed", ["0001-01-01T00:00:00+01:00", "9999-12-31T23:59:59-01:00"])
def test_a_time_with_no_utc_instant_is_invalid_not_a_crash(smoke: Any, claimed: str) -> None:
    held = {"opened_at": "2026-12-01T02:10:00Z"}
    report = verify_time(smoke, claimed, held)
    assert report.citations[0]["problems"] == ["TIME_INVALID"]
    assert f"citation {I_VAN} matches its stored record: TIME_INVALID" in report.failed
    report = verify_time(smoke, None, held, finding=claimed)
    assert "question 1: a finding's time is held by its cited records: TIME_INVALID" in report.failed


def test_a_stored_time_with_no_utc_instant_is_ignored(smoke: Any) -> None:
    report = verify_time(smoke, "2026-12-01T02:10:00Z", {"opened_at": "0001-01-01T00:00:00+01:00"})
    assert report.failed == [] and report.citations[0]["status"] == "VERIFIED"


def verify_time(smoke: Any, claimed: Any, stored_fields: dict[str, Any], finding: Any = None) -> Any:
    record = {"opened_at": None, **stored_fields}
    stub = EvidenceStub({I_VAN: (200, stored(I_VAN, record=record))})
    return verify(smoke, stub, citing(I_VAN, when=claimed, finding_time=finding))


@pytest.mark.parametrize(
    ("claimed", "stored_fields"),
    [
        pytest.param("2026-12-01T03:10:00+01:00", {"opened_at": "2026-12-01T02:10:00Z"}, id="offsets"),
        pytest.param("2026-12-01T02:10:00Z", {"opened_at": "2026-11-30T21:10:00-05:00"},
                     id="across-midnight"),
        pytest.param("2026-12-01T02:10:00.400", {"opened_at": "2026-12-01T02:10:00"}, id="naive-fraction"),
        pytest.param("2026-12-01T02:10:00", {"opened_at": "2026-12-01T09:10:00+07:00"}, id="naive-vs-aware"),
        pytest.param("2026-12-01T02:10:00Z", {"opened_at": "2026-12-01T09:10:00"}, id="aware-vs-naive"),
        pytest.param("2026-12-01T02:10:00", {"opened_at": "not a time"}, id="unreadable-stored"),
        pytest.param("", {}, id="blank-claim"),
        pytest.param(None, {}, id="no-claim"),
    ],
)  # fmt: skip
def test_equivalent_or_incomparable_times_are_not_a_mismatch(
    smoke: Any, claimed: Any, stored_fields: dict[str, Any]
) -> None:
    """The same instant written with different offsets matches. A naive (site-local) time and an
    offset-aware one are never compared: the site's time zone is not recorded."""
    report = verify_time(smoke, claimed, stored_fields)
    assert report.failed == [] and report.citations[0]["status"] == "VERIFIED"


@pytest.mark.parametrize(
    ("claimed", "stored_fields", "problem"),
    [
        pytest.param("2026-12-01T02:10:00+01:00", {"opened_at": "2026-12-01T02:10:00Z"}, "TIME_MISMATCH",
                     id="same-wall-clock-other-instant"),
        pytest.param("2026-12-01T02:10:00", {"opened_at": "2026-12-01T02:11:00"}, "TIME_MISMATCH",
                     id="naive-other-time"),
        pytest.param("2026-12-01T02:10:00Z",
                     {"opened_at": "2026-12-01T02:10:00", "closed_at": "2026-12-01T03:00:00+00:00"},
                     "TIME_MISMATCH", id="aware-compared-with-aware-only"),
        pytest.param("not a time", {"opened_at": STORED_TIME}, "TIME_INVALID", id="unreadable-claim"),
        pytest.param("2026-12-01T25:00:00", {}, "TIME_INVALID", id="impossible-claim"),
        pytest.param(1733019000, {"opened_at": STORED_TIME}, "TIME_INVALID", id="number-claim"),
    ],
)  # fmt: skip
def test_a_different_or_unreadable_time_fails(
    smoke: Any, claimed: Any, stored_fields: dict[str, Any], problem: str
) -> None:
    report = verify_time(smoke, claimed, stored_fields)
    assert report.citations[0]["problems"] == [problem]
    assert f"citation {I_VAN} matches its stored record: {problem}" in report.failed


def test_a_findings_time_is_compared_as_an_instant(smoke: Any) -> None:
    held = {"opened_at": "2026-12-01T02:10:00Z"}
    assert verify_time(smoke, None, held, finding="2026-12-01T04:10:00+02:00").failed == []
    report = verify_time(smoke, None, held, finding="2026-12-01T02:10:00+02:00")
    assert "question 1: a finding's time is held by its cited records: TIME_MISMATCH" in report.failed
    report = verify_time(smoke, None, held, finding="soon")
    assert "question 1: a finding's time is held by its cited records: TIME_INVALID" in report.failed


@pytest.mark.parametrize(
    "bad",
    ["../../missions", f"{DEMO}/../analysis", "A B", "", "-leading-dash", "x" * 121, "ID?x=1", 42, None],
)
def test_an_invalid_cited_id_is_never_requested(smoke: Any, bad: Any) -> None:
    stub = EvidenceStub()
    answer = citing(I_VAN)
    answer["response"]["findings"][0]["evidence_ids"].insert(0, bad)
    report = verify(smoke, stub, answer)
    assert stub.sent == [("GET", f"/api/v1/evidence/{I_VAN}")]  # only the valid ID was looked up
    assert report.citations[0] == {"evidence_id": None, "status": "FAILED", "problems": ["INVALID_ID"]}
    assert "a cited ID is a valid evidence ID: not requested" in report.failed


def test_at_most_40_citations_are_looked_up(smoke: Any) -> None:
    ids = [f"{DEMO}-I{n:03d}" for n in range(1, 46)]
    stub = EvidenceStub()
    report = verify(smoke, stub, citing(*ids, finding_time=STORED_TIME))
    assert len(stub.sent) == 40 and all(method == "GET" for method, _ in stub.sent)
    statuses = [c["status"] for c in report.citations]
    assert statuses == ["VERIFIED"] * 40 + ["NOT_CHECKED"] * 5
    assert "citation verification limit: 5 cited IDs beyond the first 40 not checked" in report.skipped
    assert report.failed == []  # the finding-time check is skipped when a cited ID was not looked up


def test_without_citations_the_check_is_skipped(smoke: Any) -> None:
    stub = EvidenceStub()
    report = verify(smoke, stub, {"response": {"findings": []}})
    assert stub.sent == [] and report.skipped == [
        "cited evidence matches the stored records: no finding cited evidence"
    ]


def test_verification_against_the_real_api_only_reads(smoke: Any, harness: Any, kit: Any) -> None:
    client, recorder = harness(investigating_model(kit))
    report = run(smoke, client)
    lookups = [(m, p) for m, p, _ in recorder.sent if p.startswith("/api/v1/evidence/")]
    assert lookups == [("GET", f"/api/v1/evidence/{I_VAN}")]
    assert report.citations == [
        {"evidence_id": I_VAN, "status": "VERIFIED", "http_status": 200, "error_code": None,
         "kind": "INCIDENT", "problems": []},
    ]  # fmt: skip


F_VAN = f"{DEMO}-F012811"  # the van frame
H_VAN = f"{F_VAN}-H01"  # its rule hit
T_VAN = f"{DEMO}-T000015"  # the telemetry matched to it


def test_frame_telemetry_rule_hit_and_mission_citations_verify_against_the_real_api(
    smoke: Any, harness: Any, kit: Any
) -> None:
    """Production answers cite frames and telemetry, not only incidents: each kind's stored record
    must verify (kind, mission, level and time) without a false failure."""
    final = kit.answer(
        [
            {
                "title": "Van at Gate A",
                "explanation": "Stored frame, rule hit, telemetry and mission.",
                "severity": "HIGH",
                "occurred_at": None,
                "evidence_ids": [F_VAN, H_VAN, T_VAN, DEMO],
            }
        ],
        confidence=0.6,
    )
    steps: list[Any] = [
        [
            ("get_frame_details", {"frame_id": F_VAN}),
            ("search_telemetry", {"around_time": "2026-12-09T00:37:07"}),
        ],
        "READY",
    ]
    client, recorder = harness(kit.ScriptedModel(steps, final))
    report = run(smoke, client, questions=[smoke.DEFAULT_QUESTIONS[0]])

    cited = {c["evidence_id"]: c for c in report.citations}
    assert set(cited) <= {F_VAN, H_VAN, T_VAN, DEMO} and F_VAN in cited, report.citations
    for evidence_id, result in cited.items():
        assert result["status"] == "VERIFIED", (evidence_id, result)
    assert report.failed == []
    assert set(cited) == {F_VAN, H_VAN, T_VAN, DEMO}  # every kind cited was looked up
    assert {c["kind"] for c in cited.values()} == {"FRAME", "RULE_HIT", "TELEMETRY", "MISSION"}
    lookups = [m for m, p, _ in recorder.sent if p.startswith("/api/v1/evidence/")]
    assert lookups == ["GET"] * len(cited)
