"""Read-only smoke test of a deployed AEGIS API (e.g. on Render) against an existing mission.

    $env:AEGIS_SMOKE_BASE_URL = "https://<service>.onrender.com"
    $env:AEGIS_SMOKE_API_KEY  = "<operator key>"         # or AEGIS_API_KEY; never printed
    python scripts/smoke_production.py                   # health, auth, reads, analyst status
    python scripts/smoke_production.py --ask             # ALSO asks the analyst (spends model tokens)

What it does, and only this:

- GET requests: health, liveness, the mission, its stored analysis and incidents, analyst status.
- Two deliberately unauthenticated / wrongly authenticated GETs, which must be refused (401).
- With ``--ask``: POST analyst questions (the analyst only READS evidence) and, if an
  investigation is interrupted, one POST to resume it.

It never creates, changes, analyses, seeds or deletes anything: every other method or path is
refused by ``Client`` before a request is sent. The key is read from the environment and never
printed, logged or written; neither is any response body in full.

Exit code 0 when every check passed, 1 otherwise. Render Free sleeps when idle: the first
request may take a minute (``--timeout``).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit

DEFAULT_MISSION = "AEGIS-DEMO-001"
API = "/api/v1"
DEFAULT_QUESTIONS = (
    "Investigate Gate A. What happened there, when, and how serious was it?",
    "Was the drone's telemetry recorded for those frames, and how closely does it match?",
)
FOLLOW_UP = "Which incidents in this mission are HIGH or above, and what evidence supports each?"
GENERIC_SUMMARY = "Retrieved by a tool."
SCHEMA_ERRORS = ("Extra inputs are not permitted", "not an argument of")
SIMULATED_CEILING = 0.7
MAX_RESUME_WAIT = 90.0

# The only writes-free POSTs this script may send.
_ASK = re.compile(r"^/api/v1/missions/[A-Za-z0-9_-]+/analyst/questions$")
_RESUME = re.compile(r"^/api/v1/missions/[A-Za-z0-9_-]+/analyst/investigations/[0-9a-f]{32}/resume$")

Send = Callable[[str, str, dict[str, str], bytes | None, float], tuple[int, dict[str, str], bytes]]


class WriteRefused(RuntimeError):
    """The script was asked to send a request that could change data."""


def urllib_send(
    method: str, url: str, headers: dict[str, str], body: bytes | None, timeout: float
) -> tuple[int, dict[str, str], bytes]:
    request = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.status, {k.lower(): v for k, v in response.headers.items()}, response.read()
    except urllib.error.HTTPError as exc:
        return exc.code, {k.lower(): v for k, v in exc.headers.items()}, exc.read()


@dataclass
class Response:
    status: int
    headers: dict[str, str]
    body: Any
    seconds: float

    @property
    def code(self) -> str | None:
        if isinstance(self.body, dict) and isinstance(self.body.get("error"), dict):
            return str(self.body["error"].get("code"))
        return None


class Client:
    """HTTP client that can only read, or ask/resume the analyst. The key never leaves it."""

    def __init__(
        self, base_url: str, api_key: str, *, send: Send = urllib_send, timeout: float = 120.0
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self._key = api_key
        self._send = send
        self.timeout = timeout

    def get(self, path: str, *, auth: str = "valid") -> Response:
        return self._request("GET", path, None, auth)

    def post_analyst(self, path: str, body: dict[str, Any]) -> Response:
        if not (_ASK.match(path) or _RESUME.match(path)):
            raise WriteRefused(f"refusing POST {path}: this smoke test only reads")
        return self._request("POST", path, body, "valid")

    def _request(self, method: str, path: str, body: dict[str, Any] | None, auth: str) -> Response:
        if method not in ("GET", "POST"):
            raise WriteRefused(f"refusing {method}: this smoke test only reads")
        headers = {"Accept": "application/json"}
        if auth == "valid":
            headers["Authorization"] = f"Bearer {self._key}"
        elif auth == "wrong":
            headers["Authorization"] = "Bearer " + "x" * 43  # well-formed, never a real key
        data = None
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        started = time.monotonic()
        status, response_headers, raw = self._send(method, self.base_url + path, headers, data, self.timeout)
        try:
            parsed: Any = json.loads(raw) if raw else None
        except ValueError:
            parsed = None
        return Response(status, response_headers, parsed, time.monotonic() - started)


@dataclass
class Report:
    passed: list[str] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def check(self, ok: bool, name: str, detail: str = "") -> bool:
        line = name + (f": {detail}" if detail else "")
        (self.passed if ok else self.failed).append(line)
        print(("PASS  " if ok else "FAIL  ") + line, flush=True)
        return ok

    def note(self, text: str) -> None:
        self.notes.append(text)
        print("NOTE  " + text, flush=True)


# ------------------------------------------------------------------ checks


def check_platform(client: Client, report: Report) -> bool:
    live = client.get(f"{API}/health/live", auth="none")
    report.check(live.status == 200, "liveness", f"HTTP {live.status} in {live.seconds:.1f}s")
    health = client.get(f"{API}/health", auth="none")
    body = health.body if isinstance(health.body, dict) else {}
    database = body.get("database") or {}
    ready = report.check(
        health.status == 200 and body.get("status") == "ok" and database.get("status") == "available",
        "readiness (database available)",
        f"HTTP {health.status}",
    )
    report.check(database.get("persistent") is True, "database is persistent (not in memory)")
    headers = health.headers
    report.check(headers.get("x-content-type-options") == "nosniff", "header X-Content-Type-Options")
    report.check(headers.get("x-frame-options") == "DENY", "header X-Frame-Options")
    report.check(
        "default-src 'none'" in headers.get("content-security-policy", ""), "header Content-Security-Policy"
    )
    if client.base_url.startswith("https://"):
        report.check(
            "max-age=" in headers.get("strict-transport-security", ""), "header Strict-Transport-Security"
        )
    report.check("x-request-id" in headers, "header X-Request-ID")
    return ready


def check_authentication(client: Client, mission: str, report: Report) -> None:
    path = f"{API}/missions/{mission}"
    anonymous = client.get(path, auth="none")
    report.check(
        anonymous.status == 401 and anonymous.code == "UNAUTHORIZED",
        "no key is refused",
        f"HTTP {anonymous.status}",
    )
    report.check(
        "bearer" in anonymous.headers.get("www-authenticate", "").lower(), "401 names the Bearer scheme"
    )
    wrong = client.get(path, auth="wrong")
    report.check(
        wrong.status in (401, 429) and wrong.code in ("UNAUTHORIZED", "RATE_LIMITED"),
        "a wrong key is refused",
        f"HTTP {wrong.status}",
    )


def check_reads(client: Client, mission: str, report: Report) -> bool:
    detail = client.get(f"{API}/missions/{mission}")
    body = detail.body if isinstance(detail.body, dict) else {}
    found = report.check(
        detail.status == 200 and body.get("mission_id") == mission,
        "mission is readable",
        f"HTTP {detail.status}",
    )
    if not found:
        return False
    report.check(body.get("simulated") is True, "mission is labelled simulated")
    report.note(
        f"mission status {body.get('status')}, {body.get('frame_count')} frames, "
        f"{body.get('telemetry_count')} telemetry records"
    )
    analysis = client.get(f"{API}/missions/{mission}/analysis")
    report.check(
        analysis.status == 200,
        "stored analysis exists",
        f"HTTP {analysis.status} {analysis.code or ''}".strip(),
    )
    incidents = client.get(f"{API}/missions/{mission}/incidents?page_size=100")
    items = incidents.body.get("items", []) if isinstance(incidents.body, dict) else []
    report.check(incidents.status == 200, "incidents are readable", f"{len(items)} incidents")
    return True


def check_analyst_status(client: Client, report: Report, expect_provider: str | None) -> bool:
    status = client.get(f"{API}/analyst/status")
    body = status.body if isinstance(status.body, dict) else {}
    ok = report.check(
        status.status == 200 and body.get("ready") is True,
        "analyst model is ready",
        f"provider {body.get('provider')}, model {body.get('model')}",
    )
    if expect_provider:
        report.check(body.get("provider") == expect_provider, f"active provider is {expect_provider}")
    fallback = body.get("fallback")
    if fallback:
        report.check(
            bool(fallback.get("configured")),
            "fallback provider is configured",
            f"{fallback.get('provider')}, ready={fallback.get('ready')}",
        )
    if body.get("notice"):
        report.note(f"analyst notice: {body['notice']}")
    return ok


def check_answer(answer: dict[str, Any], report: Report, label: str) -> None:
    """The qualities the hardening promised, on one analyst answer."""
    response = answer.get("response") or {}
    report.check(
        response.get("status") == "COMPLETE", f"{label}: status COMPLETE", str(response.get("status"))
    )
    trace = response.get("tool_trace") or []
    schema_errors = [t for t in trace if any(e in (t.get("error") or "") for e in SCHEMA_ERRORS)]
    report.check(
        not schema_errors,
        f"{label}: no tool-argument schema errors",
        f"{len(trace)} tool calls, {sum(1 for t in trace if not t.get('ok'))} failed",
    )
    evidence = [e for f in response.get("findings") or [] for e in f.get("evidence") or []]
    evidence += response.get("retrieved_evidence") or []
    generic = [
        e["evidence_id"] for e in evidence if (e.get("summary") or "").strip() in ("", GENERIC_SUMMARY)
    ]
    report.check(not generic, f"{label}: every evidence item is described", f"{len(evidence)} items")
    retrieved = {e["evidence_id"] for e in response.get("retrieved_evidence") or []}
    cited = {i for f in response.get("findings") or [] for i in f.get("evidence_ids") or []}
    report.check(
        cited <= retrieved | {e["evidence_id"] for e in evidence}, f"{label}: citations were retrieved"
    )
    confidence = response.get("confidence")
    if response.get("simulated"):
        report.check(
            isinstance(confidence, int | float) and confidence <= SIMULATED_CEILING,
            f"{label}: confidence calibrated for simulated data",
            f"{confidence}",
        )
    report.check(
        bool(response.get("confidence_basis")),
        f"{label}: confidence basis explained",
        f"label {response.get('confidence_label')}, model said {response.get('model_confidence')}",
    )
    report.check(
        bool(response.get("final_answer_provider")),
        f"{label}: answering provider recorded",
        str(response.get("final_answer_provider")),
    )
    if response.get("removed_citations"):
        report.note(f"{label}: {len(response['removed_citations'])} unverifiable citation(s) removed")
    for notice in response.get("notices") or []:
        report.note(f"{label}: {notice}")
    report.note(
        f"{label}: {len(response.get('findings') or [])} findings, {response.get('rounds')} rounds, "
        f"{response.get('duration_ms')} ms, investigation {response.get('investigation_id')}"
    )


def ask(
    client: Client,
    mission: str,
    question: str,
    conversation: dict[str, Any] | None,
    report: Report,
    label: str,
    sleep: Callable[[float], None] = time.sleep,
) -> dict[str, Any] | None:
    path = f"{API}/missions/{mission}/analyst/questions"
    body: dict[str, Any] = {"question": question}
    if conversation is not None:
        body["conversation"] = conversation
    reply = client.post_analyst(path, body)
    if reply.status == 200 and isinstance(reply.body, dict):
        return reply.body
    error = reply.body.get("error") if isinstance(reply.body, dict) else None
    details = (error.get("details") if isinstance(error, dict) else None) or {}
    if reply.status == 503 and details.get("resumable") and details.get("investigation_id"):
        wait = min(MAX_RESUME_WAIT, float(reply.headers.get("retry-after") or 5))
        report.note(f"{label}: interrupted after evidence was gathered; resuming in {wait:.0f}s")
        report.check(bool(details.get("partial_response")), f"{label}: interrupted answer keeps its evidence")
        sleep(wait)
        resumed = client.post_analyst(
            f"{API}/missions/{mission}/analyst/investigations/{details['investigation_id']}/resume", {}
        )
        if report.check(
            resumed.status == 200, f"{label}: interrupted investigation resumed", f"HTTP {resumed.status}"
        ):
            return resumed.body if isinstance(resumed.body, dict) else None
        return None
    report.check(False, f"{label}: analyst answered", f"HTTP {reply.status} {reply.code or ''}".strip())
    return None


def run(
    client: Client,
    *,
    mission: str,
    ask_questions: bool,
    questions: list[str],
    expect_provider: str | None,
    sleep: Callable[[float], None] = time.sleep,
) -> Report:
    report = Report()
    if not check_platform(client, report):
        report.note("the API is not ready; later checks may fail for that reason")
    check_authentication(client, mission, report)
    if not check_reads(client, mission, report):
        return report
    ready = check_analyst_status(client, report, expect_provider)
    if not ask_questions:
        report.note("analyst questions skipped (pass --ask to spend model tokens on them)")
        return report
    if not ready:
        report.note("asking anyway: status can be stale while a provider cools down")
    conversation: dict[str, Any] | None = None
    for number, question in enumerate(questions, 1):
        answer = ask(client, mission, question, None, report, f"question {number}", sleep)
        if answer:
            check_answer(answer, report, f"question {number}")
            conversation = conversation or answer.get("conversation")
    if conversation is not None:
        answer = ask(client, mission, FOLLOW_UP, conversation, report, "follow-up", sleep)
        if answer:
            check_answer(answer, report, "follow-up")
            same = (answer.get("conversation") or {}).get("conversation_id") == conversation.get(
                "conversation_id"
            )
            report.check(same, "follow-up keeps the conversation ID")
    return report


def _base_url(value: str) -> str:
    parts = urlsplit(value)
    local = parts.hostname in ("127.0.0.1", "localhost", "::1")
    if parts.scheme != "https" and not (parts.scheme == "http" and local):
        raise SystemExit(
            "the base URL must be https:// (http:// only for localhost): the key is sent with it"
        )
    if parts.path not in ("", "/") or parts.query or parts.username or parts.password:
        raise SystemExit("give the base URL only, e.g. https://<service>.onrender.com")
    return value.rstrip("/")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument(
        "--base-url",
        default=os.environ.get("AEGIS_SMOKE_BASE_URL", ""),
        help="deployed API base URL (default: AEGIS_SMOKE_BASE_URL)",
    )
    parser.add_argument("--mission", default=DEFAULT_MISSION)
    parser.add_argument("--ask", action="store_true", help="also ask the analyst (spends model tokens)")
    parser.add_argument("--question", action="append", help="a question to ask (repeatable)")
    parser.add_argument("--expect-provider", default="groq", help="expected active provider ('' to skip)")
    parser.add_argument("--timeout", type=float, default=120.0, help="seconds per request")
    args = parser.parse_args(argv)
    if not args.base_url:
        parser.error("set AEGIS_SMOKE_BASE_URL or pass --base-url")
    key = (os.environ.get("AEGIS_SMOKE_API_KEY") or os.environ.get("AEGIS_API_KEY") or "").strip()
    if not key:
        parser.error("set AEGIS_SMOKE_API_KEY (the operator key); it is never printed")
    client = Client(_base_url(args.base_url), key, timeout=args.timeout)
    report = run(
        client,
        mission=args.mission,
        ask_questions=args.ask,
        questions=args.question or list(DEFAULT_QUESTIONS),
        expect_provider=args.expect_provider or None,
    )
    print(f"\n{len(report.passed)} passed, {len(report.failed)} failed")
    for line in report.failed:
        print("  FAILED: " + line)
    return 1 if report.failed else 0


if __name__ == "__main__":
    sys.exit(main())
