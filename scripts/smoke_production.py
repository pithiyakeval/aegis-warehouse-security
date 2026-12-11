"""Read-only smoke test of a deployed AEGIS API (e.g. on Render) against an existing mission.

    $env:AEGIS_SMOKE_BASE_URL = "https://<service>.onrender.com"
    $env:AEGIS_SMOKE_API_KEY  = "<operator key>"         # or AEGIS_API_KEY; never printed
    python scripts/smoke_production.py                   # health, auth, reads, analyst status
    python scripts/smoke_production.py --ask             # ALSO asks the analyst (spends model tokens)

What it does, and only this:

- GET requests: health, liveness, the mission, its stored analysis and incidents, analyst status.
- Two deliberately unauthenticated / wrongly authenticated GETs, which must be refused (401).
- With ``--ask``: POST analyst questions (the analyst only READS evidence) and, if an
  investigation is interrupted, one POST to resume it. Then every cited evidence ID (at most
  ``MAX_CITATIONS``, each validated first) is resolved with ``GET /api/v1/evidence/{id}`` and
  compared with what the answer claimed about it.

It never creates, changes, analyses, seeds or deletes anything: every other method or path is
refused by ``Client`` before a request is sent. The key is read from the environment and never
printed, logged or written; neither is any response body in full.

``--report PATH`` also saves a JSON report, written atomically and never over an existing file.
It is built from explicit allowlists (known codes, providers and model families, IDs with the
platform's own structure, numbers, the script's own check text and the agent's recognised
sentences) and never contains the key, prompts, questions, answers, evidence contents,
reasoning or provider error text. It still names the deployment, the mission and its
evidence IDs: it is a PRIVATE operational artifact, not a document to publish.

A mission that was never analysed answers ``GET .../analysis`` with exactly HTTP 404
``ANALYSIS_NOT_FOUND``. Analysis is a separate, approved write, so that one response is reported
as SKIP, not FAIL; ``--require-analysis`` makes it a failure. Every other unexpected response
(another 404 code, 5xx, an unreadable body) is still a failure.

Exit code 0 when no check failed (skipped checks are listed), 1 otherwise. Render Free sleeps
when idle: the first request may take a minute (``--timeout``).
"""

from __future__ import annotations

import argparse
import functools
import hashlib
import json
import os
import re
import sys
import tempfile
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, NamedTuple
from urllib.parse import quote, urlsplit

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
NOT_ANALYSED = "ANALYSIS_NOT_FOUND"  # the only response a check may skip on
NEVER_ANALYSED = (
    "the mission was never analysed. Analysis is a separate, approved write; "
    "pass --require-analysis to treat this as a failure"
)

# Citation verification: the API's own evidence-ID pattern (EvidenceIdPath), checked before any
# ID is put in a URL, and a bound on the number of lookups per run.
EVIDENCE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,119}$")
MAX_CITATIONS = 40
UNREADABLE_SUMMARY = "its details could not be read back"  # the agent's fallback description
TIME_KEYS = ("timestamp", "occurred_at", "opened_at", "last_seen", "closed_at")
LEVEL_NAMES = {1: "LOW", 2: "MEDIUM", 3: "HIGH", 4: "CRITICAL"}  # stored records hold the number

REPORT_SCHEMA_VERSION = 1
REPORT_CLASSIFICATION = (
    "PRIVATE operational artifact: names the deployment host, the mission and its evidence IDs. "
    "Do not publish, attach to public issues or commit."
)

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
        # One entry per request, as sent and received; sanitised by ``build_report`` before saving.
        self.requests: list[dict[str, Any]] = []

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
        response = Response(status, response_headers, parsed, time.monotonic() - started)
        self.requests.append(
            {
                "method": method,
                "path": path,
                "auth": auth,
                "status": status,
                "seconds": round(response.seconds, 3),
                "request_id": response_headers.get("x-request-id"),
                "error_code": response.code,
            }
        )
        return response


@dataclass
class Report:
    passed: list[str] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    entries: list[tuple[str, str, str]] = field(default_factory=list)  # (status, name, detail)
    investigations: list[dict[str, Any]] = field(default_factory=list)  # sanitised, see below
    citations: list[dict[str, Any]] = field(default_factory=list)  # one per cited ID

    def check(self, ok: bool, name: str, detail: str = "") -> bool:
        line = name + (f": {detail}" if detail else "")
        (self.passed if ok else self.failed).append(line)
        self.entries.append(("PASS" if ok else "FAIL", name, detail))
        print(("PASS  " if ok else "FAIL  ") + line, flush=True)
        return ok

    def skip(self, name: str, detail: str) -> None:
        """A check that could not apply to this data. Not a pass, and not a failure."""
        line = f"{name}: {detail}"
        self.skipped.append(line)
        self.entries.append(("SKIP", name, detail))
        print("SKIP  " + line, flush=True)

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


def check_stored_analysis(client: Client, mission: str, report: Report, *, required: bool) -> None:
    """200 passes. Exactly 404 ANALYSIS_NOT_FOUND (never analysed) is skipped unless ``required``.
    Anything else fails: a 503 or another 404 code is a deployment problem, not missing data."""
    analysis = client.get(f"{API}/missions/{mission}/analysis")
    outcome = f"HTTP {analysis.status} {analysis.code or ''}".strip()
    if analysis.status == 404 and analysis.code == NOT_ANALYSED and not required:
        report.skip("stored analysis exists", f"{outcome}: {NEVER_ANALYSED}")
        report.note("without a stored analysis the mission has no incidents for the analyst to cite")
        return
    report.check(analysis.status == 200, "stored analysis exists", outcome)


def check_reads(client: Client, mission: str, report: Report, *, require_analysis: bool = False) -> bool:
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
    check_stored_analysis(client, mission, report, required=require_analysis)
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
    outcome: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """One analyst question (and at most one resume). ``outcome``, if given, receives the HTTP
    facts of the exchange for the report: statuses, error codes, the interruption and resume."""
    facts: dict[str, Any] = outcome if outcome is not None else {}
    path = f"{API}/missions/{mission}/analyst/questions"
    body: dict[str, Any] = {"question": question}
    if conversation is not None:
        body["conversation"] = conversation
    reply = client.post_analyst(path, body)
    facts.update(http_status=reply.status, error_code=reply.code, interrupted=False)
    if reply.status == 200 and isinstance(reply.body, dict):
        return reply.body
    error = reply.body.get("error") if isinstance(reply.body, dict) else None
    details = (error.get("details") if isinstance(error, dict) else None) or {}
    if reply.status == 503 and details.get("resumable") and details.get("investigation_id"):
        wait = min(MAX_RESUME_WAIT, float(reply.headers.get("retry-after") or 5))
        facts.update(
            interrupted=True,
            interrupted_investigation_id=details.get("investigation_id"),
            retry_after_seconds=wait,
        )
        report.note(f"{label}: interrupted after evidence was gathered; resuming in {wait:.0f}s")
        report.check(bool(details.get("partial_response")), f"{label}: interrupted answer keeps its evidence")
        sleep(wait)
        resumed = client.post_analyst(
            f"{API}/missions/{mission}/analyst/investigations/{details['investigation_id']}/resume", {}
        )
        facts.update(resume_http_status=resumed.status, resume_error_code=resumed.code)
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
    require_analysis: bool = False,
    sleep: Callable[[float], None] = time.sleep,
    report: Report | None = None,
) -> Report:
    """Every check, in order. ``report`` may be passed in so that the caller keeps what was
    recorded even if a request raises part-way (e.g. the service is unreachable)."""
    report = report if report is not None else Report()
    if not check_platform(client, report):
        report.note("the API is not ready; later checks may fail for that reason")
    check_authentication(client, mission, report)
    if not check_reads(client, mission, report, require_analysis=require_analysis):
        return report
    ready = check_analyst_status(client, report, expect_provider)
    if not ask_questions:
        report.note("analyst questions skipped (pass --ask to spend model tokens on them)")
        return report
    if not ready:
        report.note("asking anyway: status can be stale while a provider cools down")
    answers: list[tuple[str, dict[str, Any]]] = []

    def asked(question: str, conversation: dict[str, Any] | None, label: str) -> dict[str, Any] | None:
        facts: dict[str, Any] = {}
        answer = ask(client, mission, question, conversation, report, label, sleep, outcome=facts)
        report.investigations.append(investigation_record(label, question, answer, facts, mission=mission))
        if answer:
            check_answer(answer, report, label)
            answers.append((label, answer))
        return answer

    conversation: dict[str, Any] | None = None
    for number, question in enumerate(questions, 1):
        answer = asked(question, None, f"question {number}")
        if answer:
            conversation = conversation or answer.get("conversation")
    if conversation is not None:
        answer = asked(FOLLOW_UP, conversation, "follow-up")
        if answer:
            same = (answer.get("conversation") or {}).get("conversation_id") == conversation.get(
                "conversation_id"
            )
            report.check(same, "follow-up keeps the conversation ID")
    verify_citations(client, mission, answers, report)
    return report


# ------------------------------------------------------------------ citation verification


def _norm_time(value: Any) -> str | None:
    """A timestamp in a comparable form, or None if it cannot be read as an ISO 8601 time.

    - With an offset (``Z``, ``+01:00``...): converted to UTC and compared as an instant, so
      ``03:10:00+01:00`` and ``02:10:00Z`` are the same time. Returned as ``"utc <ISO>"``.
    - Without one (naive): the platform's site-local event time (``occurred_at``, ``timestamp``:
      see ``aegis.domain.evidence``). The site's time zone is not recorded, so it cannot be
      converted: it is compared only with other naive times, as written. ``"local <ISO>"``.

    A naive and an offset-aware time are never equal, and ``_time_verdict`` never compares them.
    Seconds precision (fractions dropped), like the agent's own check.

    A time that parses but has no UTC instant Python can represent (e.g.
    ``0001-01-01T00:00:00+01:00`` is before year 1 in UTC) cannot be read either: None."""
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.strip().replace(" ", "T"))
        if parsed.utcoffset() is None:
            return "local " + parsed.replace(tzinfo=None).isoformat(timespec="seconds")
        instant = parsed.astimezone(UTC)
    except (ValueError, OverflowError):
        return None
    return "utc " + instant.replace(tzinfo=None).isoformat(timespec="seconds")


def _stated(value: Any) -> bool:
    """Whether an answer stated a time at all: null and blank mean no time was given."""
    return value is not None and not (isinstance(value, str) and not value.strip())


def _time_verdict(value: Any, held: set[str]) -> str | None:
    """``TIME_INVALID`` for a stated time that cannot be read, ``TIME_MISMATCH`` for one the
    stored records do not hold, else None. Only times of the same form are compared: a naive
    time against the records' naive times, an offset-aware one against their aware times. If
    the records hold no time of that form, nothing can be compared and nothing is claimed."""
    if not _stated(value):
        return None
    when = _norm_time(value)
    if when is None:
        return "TIME_INVALID"
    form = when.split(" ", 1)[0]
    comparable = {t for t in held if t.split(" ", 1)[0] == form}
    return "TIME_MISMATCH" if comparable and when not in comparable else None


def _record_times(record: Any) -> set[str]:
    """The times a stored record states: its own time fields and those of the objects it
    directly contains (e.g. a frame record's ``frame.timestamp``). Lists are not searched, so a
    frame is never matched by the time of a telemetry record listed inside it."""
    times: set[str] = set()
    if not isinstance(record, dict):
        return times
    for scope in [record, *(v for v in record.values() if isinstance(v, dict))]:
        for key in TIME_KEYS:
            if (when := _norm_time(scope.get(key))) is not None:
                times.add(when)
    return times


def _level_name(value: Any) -> str | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return LEVEL_NAMES.get(value)
    return value.upper() if isinstance(value, str) and value.upper() in LEVEL_NAMES.values() else None


def verify_citations(
    client: Client,
    mission: str,
    answers: list[tuple[str, dict[str, Any]]],
    report: Report,
    *,
    limit: int = MAX_CITATIONS,
) -> None:
    """Resolve each cited evidence ID with ``GET /api/v1/evidence/{id}`` and compare the stored
    record with what the answers claimed: same ID, same mission, same kind, same stored level,
    a stated time the record holds, and a real description. Then each finding's time must be one
    its cited records hold.

    At most ``limit`` lookups (GET only); IDs are de-duplicated across answers, and an ID that
    does not match the API's evidence-ID pattern is failed without any request. This checks the
    answers against storage; it shares the API's evidence resolver with the agent itself."""
    claims: dict[str, list[dict[str, Any]]] = {}
    order: list[Any] = []
    findings: list[tuple[str, dict[str, Any]]] = []
    for label, answer in answers:
        response = answer.get("response") or {}
        for finding in response.get("findings") or []:
            if not isinstance(finding, dict):
                continue
            findings.append((label, finding))
            for ref in finding.get("evidence") or []:
                if isinstance(ref, dict) and isinstance(ref.get("evidence_id"), str):
                    claims.setdefault(ref["evidence_id"], []).append(ref)
            for evidence_id in finding.get("evidence_ids") or []:
                if evidence_id not in order:
                    order.append(evidence_id)
    name = "cited evidence matches the stored records"
    if not order:
        report.skip(name, "no finding cited evidence")
        return

    stored_times: dict[str, set[str]] = {}
    checked = verified = 0
    for evidence_id in order:
        if not isinstance(evidence_id, str) or not EVIDENCE_ID.fullmatch(evidence_id):
            report.citations.append({"evidence_id": None, "status": "FAILED", "problems": ["INVALID_ID"]})
            report.check(False, "a cited ID is a valid evidence ID", "not requested")
            continue
        if checked >= limit:
            report.citations.append({"evidence_id": evidence_id, "status": "NOT_CHECKED", "problems": []})
            continue
        checked += 1
        reply = client.get(f"{API}/evidence/{quote(evidence_id, safe='')}")
        body = reply.body if isinstance(reply.body, dict) else {}
        record: dict[str, Any] = body["record"] if isinstance(body.get("record"), dict) else {}
        problems: list[str] = []
        if reply.status != 200:
            problems.append("NOT_RESOLVED")
        else:
            if body.get("evidence_id") != evidence_id:
                problems.append("ID_MISMATCH")
            if body.get("mission_id") != mission:
                problems.append("MISSION_MISMATCH")
            times = _record_times(record)
            stored_times[evidence_id] = times
            stored_level = _level_name(record.get("level"))
            if not claims.get(evidence_id):
                problems.append("NOT_DESCRIBED")
            for claim in claims.get(evidence_id, []):
                if claim.get("kind") != body.get("kind"):
                    problems.append("KIND_MISMATCH")
                claimed_level = (claim.get("details") or {}).get("level")
                if None not in (claimed_level, stored_level) and _level_name(claimed_level) != stored_level:
                    problems.append("LEVEL_MISMATCH")
                if verdict := _time_verdict(claim.get("occurred_at"), times):
                    problems.append(verdict)
                summary = (claim.get("summary") or "").strip()
                if not summary or summary == GENERIC_SUMMARY or UNREADABLE_SUMMARY in summary:
                    problems.append("NOT_DESCRIBED")
        problems = list(dict.fromkeys(problems))
        report.citations.append(
            {
                "evidence_id": evidence_id,
                "status": "FAILED" if problems else "VERIFIED",
                "http_status": reply.status,
                "error_code": _api_code(reply.code),
                "kind": _choice(body.get("kind"), EVIDENCE_KINDS),
                "problems": problems,
            }
        )
        if problems:
            report.check(False, f"citation {evidence_id} matches its stored record", ", ".join(problems))
        else:
            verified += 1

    for label, finding in findings:
        ids = [i for i in finding.get("evidence_ids") or [] if isinstance(i, str)]
        if not ids or any(i not in stored_times for i in ids):
            continue  # nothing cited, or a cited record was not resolved / not checked
        held: set[str] = set().union(*(stored_times[i] for i in ids))
        if verdict := _time_verdict(finding.get("occurred_at"), held):
            report.check(False, f"{label}: a finding's time is held by its cited records", verdict)

    report.check(verified == checked, name, f"{verified}/{checked} cited IDs verified")
    beyond = sum(1 for c in report.citations if c["status"] == "NOT_CHECKED")
    if beyond:
        report.skip("citation verification limit", f"{beyond} cited IDs beyond the first {limit} not checked")


# ------------------------------------------------------------------ the private report
#
# Built field by field from explicit allowlists. A value is kept only if it is a number, a
# boolean, a member of a fixed set the script knows (API error codes, providers, statuses,
# evidence kinds, problem codes), an ID with the platform's own structure (evidence IDs of the
# tested mission, 32-hex investigation, conversation and request IDs), a model name of a known
# family, a sentence the script itself writes (check names and details: the templates below)
# or a sentence it recognises from the agent (confidence basis). Nothing is kept for merely
# looking harmless: a plain word such as ``Password`` sent by the server in place of a provider,
# code, model or ID fails every allowlist. A present but unrecognised value is ``[withheld]``.
# Free text from the API (answers, summaries, explanations, limitations, evidence
# descriptions, provider error messages) is never copied.

WITHHELD = "[withheld]"
_HEX32 = re.compile(r"^[0-9a-f]{32}$")  # uuid4().hex: investigation, conversation, X-Request-ID
_HOST = re.compile(r"^[A-Za-z0-9.-]{1,253}$")  # from the operator's --base-url, not the server
_EXCEPTION = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")  # a class name raised in this process
_STAGE = re.compile(
    r"^(?:round \d{1,2}|final answer|final answer \(simpler retry\)|final answer \(finalizer\))$"
)
_LABEL = r"(?:question \d{1,2}|follow-up)"  # the script's own labels for its questions
_STATUSES = frozenset({"COMPLETE", "NO_VALID_ANSWER", "INTERRUPTED"})
_LABELS = frozenset({"NONE", "LOW", "MODERATE", "HIGH"})
_SEVERITIES = frozenset({"CRITICAL", "HIGH", "MEDIUM", "LOW", "INFO"})
_SEVERITY_BASES = frozenset({"INCIDENT_LEVEL", "RULE_HIT_LEVEL", "MODEL_ASSESSMENT"})
_CHECK_STATUSES = frozenset({"PASS", "FAIL", "SKIP"})
_METHODS = frozenset({"GET", "POST"})
_AUTH = frozenset({"valid", "wrong", "none"})
CITATION_STATUSES = frozenset({"VERIFIED", "FAILED", "NOT_CHECKED"})
PROBLEM_CODES = frozenset(
    {
        "INVALID_ID", "NOT_RESOLVED", "ID_MISMATCH", "MISSION_MISMATCH", "KIND_MISMATCH",
        "LEVEL_MISMATCH", "TIME_MISMATCH", "TIME_INVALID", "NOT_DESCRIBED",
    }
)  # fmt: skip
# aegis.domain.evidence.EvidenceKind
EVIDENCE_KINDS = frozenset(
    {
        "MISSION", "FRAME", "TELEMETRY", "DETECTION", "RULE_HIT", "INCIDENT", "NOTIFICATION",
        "AUDIT", "SESSION_OBSERVATION", "SESSION_INCIDENT",
    }
)  # fmt: skip
# The API's error codes (aegis.interfaces.api: errors.py, security.py, the routers; docs/API.md),
# plus the generic HTTP_<status> for other HTTP errors.
API_ERROR_CODES = frozenset(
    {
        "AMBIGUOUS_EVIDENCE_ID", "ANALYSIS_NOT_FOUND", "CONCURRENT_UPDATE", "CONFLICTING_RECORD",
        "DATA_INTEGRITY_ERROR", "DATABASE_UNAVAILABLE", "DUPLICATE_RECORD", "EVIDENCE_NOT_FOUND",
        "FORBIDDEN", "FRAME_NOT_FOUND", "INTERNAL_ERROR", "INVALID_FRAME", "INVALID_INPUT",
        "INVALID_STATE_TRANSITION", "INVALID_TELEMETRY", "INVALID_TIME_RANGE",
        "INVESTIGATION_NOT_FOUND", "LLM_BAD_RESPONSE", "LLM_UNAVAILABLE", "LOCALHOST_ONLY",
        "METHOD_NOT_ALLOWED", "MISSION_NOT_FOUND", "MISSION_NOT_READY", "NOT_FOUND",
        "PROTECTED_RECORD", "RATE_LIMITED", "RECORD_NOT_FOUND", "REQUEST_REJECTED",
        "SESSION_SCOPED_EVIDENCE", "UNAUTHORIZED", "VALIDATION_ERROR",
    }
)  # fmt: skip
_HTTP_ERROR = r"HTTP_[1-5]\d\d"
# A provider's code for a structured answer it could not produce (Groq's error codes, Gemini's
# statuses), as the agent quotes it in a notice.
PROVIDER_ERROR_CODES = frozenset(
    {"tool_use_failed", "json_validate_failed", "INVALID_ARGUMENT", "FAILED_PRECONDITION", "OUT_OF_RANGE"}
)
PROVIDERS = frozenset({"groq", "gemini", "ollama", "none"})  # aegis.core.config.LLM_PROVIDERS
# Model names of known families: the configured defaults and their siblings. Every part is a
# fixed word or digits, so no free word fits; any other model name is reported as withheld.
_MODEL_FAMILIES = (
    r"openai/gpt-oss-\d{1,4}b",
    r"gemini-\d{1,2}(?:\.\d{1,2})?-(?:flash|pro)(?:-(?:lite|preview|latest|exp|thinking|\d{2,8}))*",
    r"gemma-?\d{1,2}(?:\.\d)?(?:-\d{1,3}b)?(?:-it)?(?::\d{1,3}b)?",
    r"(?:meta-llama/)?llama-\d(?:\.\d)?-\d{1,3}b-(?:versatile|instant|preview|instruct)",
    r"meta-llama/llama-4-(?:scout|maverick)-17b-\d{1,3}e-instruct",
    r"qwen/qwen\d(?:\.\d)?-\d{1,3}b",
    r"(?:ministral|mistral)(?:-\d{1,2})?:\d{1,3}b",
    r"(?:llama|qwen)\d(?:\.\d)?:\d{1,3}b",
)
_MODEL_NAME = "(?:" + "|".join(_MODEL_FAMILIES) + ")"
_MODEL = re.compile(rf"^{_MODEL_NAME}$")
_COMBINED_MODEL = re.compile(rf"^({_MODEL_NAME}) \(investigation\) \+ ({_MODEL_NAME}) \(final answer\)$")

# Every check name and detail the script writes, with typed slots. A saved name or detail must
# match one of these in full, else it is ``[withheld]``. A test keeps the names in step with the
# script's own ``report.check`` / ``report.skip`` calls.
CHECK_NAMES = (
    "liveness",
    "readiness (database available)",
    "database is persistent (not in memory)",
    "header X-Content-Type-Options",
    "header X-Frame-Options",
    "header Content-Security-Policy",
    "header Strict-Transport-Security",
    "header X-Request-ID",
    "no key is refused",
    "401 names the Bearer scheme",
    "a wrong key is refused",
    "stored analysis exists",
    "mission is readable",
    "mission is labelled simulated",
    "incidents are readable",
    "analyst model is ready",
    "active provider is {provider}",
    "fallback provider is configured",
    "{label}: interrupted answer keeps its evidence",
    "{label}: interrupted investigation resumed",
    "{label}: analyst answered",
    "{label}: status COMPLETE",
    "{label}: no tool-argument schema errors",
    "{label}: every evidence item is described",
    "{label}: citations were retrieved",
    "{label}: confidence calibrated for simulated data",
    "{label}: confidence basis explained",
    "{label}: answering provider recorded",
    "follow-up keeps the conversation ID",
    "a cited ID is a valid evidence ID",
    "citation {evidence_id} matches its stored record",
    "{label}: a finding's time is held by its cited records",
    "cited evidence matches the stored records",
    "citation verification limit",
)
CHECK_DETAILS = (
    "",
    "HTTP {status}",
    "HTTP {status} {code}",
    "HTTP {status} in {seconds}s",
    "HTTP {status} {code}: " + NEVER_ANALYSED,
    "{n} incidents",
    "provider {provider}, model {model}",
    "{provider}, ready={bool}",
    "{run_status}",
    "{n} tool calls, {n} failed",
    "{n} items",
    "{number}",
    "label {confidence_label}, model said {number}",
    "{answerer}",
    "not requested",
    "{problems}",
    "{n}/{n} cited IDs verified",
    "no finding cited evidence",
    "{n} cited IDs beyond the first {n} not checked",
)
_SLOT = re.compile(r"\{(\w+)\}")

# The agent's confidence-basis sentences (application/analyst/agent.py, ``_calibrated``). Kept
# verbatim; a test checks each reason still exists in the agent so a change is noticed.
BASIS_REASONS = (
    "No finding is backed by retrieved evidence.",
    "The mission is simulated and its perception is text-based (no computer vision): conclusions "
    "about real-world events cannot be stronger than that.",
    "The findings rest only on telemetry or mission metadata, which cannot show what was observed.",
    "The investigation was incomplete (tool budget or round limit reached, interrupted, or a tool "
    "call failed and was not recovered).",
    "The model requested no evidence tool.",
    "No interpretation was written, so there is nothing to be confident in.",
)
_LIMITATION_REASON = r"The model itself listed \d{1,3} limitation\(s\)\."
_BASIS = (
    re.compile(r"^The model stated \d\.\d{2}\.$"),
    re.compile(r"^Scaled by the share of its citations that were retrieved \(\d{1,4}/\d{1,4}\)\.$"),
    re.compile(
        r"^Capped at \d\.\d{2}: (?:"
        + "|".join(re.escape(r) for r in BASIS_REASONS)
        + "|"
        + _LIMITATION_REASON
        + r")$"
    ),
    re.compile(r"^" + re.escape(BASIS_REASONS[-1]) + r"$"),
)

# Notices become codes; their text (which can quote provider error messages) is never kept.
_REASON = (
    r"\((?:error code ([A-Za-z0-9_]{1,64})"
    r"|structured output failed|invalid answer|unusable reply)\)"
)  # the agent's fixed reason phrases; never provider text
_SIMPLER_RETRY = re.compile(
    r"^\S{1,100} could not generate the structured answer "
    + _REASON
    + r"; a simpler retry from the same evidence succeeded\.$"
)
_FINALIZER = re.compile(
    r"^\S{1,100} could not generate the structured answer "
    + _REASON
    + r", also on a simpler retry; (\S{1,100}) wrote the final answer from the same retrieved "
    r"evidence\. No tool was run again\.$"
)
# The start of the agent's fixed round-limit limitation; only a yes/no is reported, never the text.
ROUND_LIMIT_PREFIX = "The investigation reached its round limit ("
_SWITCH = re.compile(r"Continuing investigation with ([A-Za-z]{1,20})\.$")
_RESUMED = re.compile(r"^Resumed investigation ([0-9a-f]{32}): ")
_NO_ANSWER = "No language model produced a valid final answer ("


def _token(value: Any, pattern: re.Pattern[str]) -> str | None:
    """``value`` if it matches ``pattern``; None if absent; ``[withheld]`` otherwise."""
    if value is None:
        return None
    return value if isinstance(value, str) and pattern.fullmatch(value) else WITHHELD


def _choice(value: Any, allowed: frozenset[str]) -> str | None:
    """``value`` if it is one of ``allowed``; None if absent; ``[withheld]`` otherwise."""
    if value is None:
        return None
    return value if isinstance(value, str) and value in allowed else WITHHELD


def _api_code(value: Any) -> str | None:
    if isinstance(value, str) and re.fullmatch(_HTTP_ERROR, value):
        return value
    return _choice(value, API_ERROR_CODES)


def _model_name(value: Any) -> str | None:
    """A model name of a known family, or the agent's "<a> (investigation) + <b> (final answer)"."""
    if value is None:
        return None
    if isinstance(value, str) and (_MODEL.fullmatch(value) or _COMBINED_MODEL.fullmatch(value)):
        return value
    return WITHHELD


def _answerer(value: Any) -> str | None:
    """The agent names the answering provider, or the model when the provider is unknown."""
    return value if isinstance(value, str) and value in PROVIDERS else _model_name(value)


def _compile(template: str, slots: dict[str, str]) -> re.Pattern[str]:
    parts = _SLOT.split(template)  # literal, slot name, literal, slot name, ...
    return re.compile("".join(re.escape(p) if i % 2 == 0 else slots[p] for i, p in enumerate(parts)))


class Allowlist(NamedTuple):
    """The patterns that depend on the tested mission (evidence IDs, request paths, check text)."""

    evidence: re.Pattern[str]
    path: re.Pattern[str]
    names: tuple[re.Pattern[str], ...]
    details: tuple[re.Pattern[str], ...]

    def evidence_id(self, value: Any) -> str | None:
        if value is None:
            return None
        ok = isinstance(value, str) and EVIDENCE_ID.fullmatch(value) and self.evidence.fullmatch(value)
        return value if ok else WITHHELD

    def ids(self, values: Any, cap: int = 100) -> list[str]:
        """The evidence IDs of this mission among ``values``; anything else is left out."""
        items = values if isinstance(values, list) else []
        return [v for v in items if self.evidence_id(v) not in (None, WITHHELD)][:cap]

    def text(self, value: Any, patterns: tuple[re.Pattern[str], ...]) -> str:
        if isinstance(value, str) and any(p.fullmatch(value) for p in patterns):
            return value
        return WITHHELD


@functools.lru_cache(maxsize=8)
def allowlist(mission: str) -> Allowlist:
    """Evidence IDs follow ``aegis.domain.evidence``: the mission itself, its frames, telemetry,
    detections, rule hits, incidents and notifications, and audit entries. IDs of another
    mission, session-scoped IDs and anything else are withheld. ``mission`` comes from the
    operator (``--mission``), not from the server."""
    if EVIDENCE_ID.fullmatch(mission):
        m = re.escape(mission)
        evidence = (
            rf"(?:{m}(?:-F\d{{6,}}(?:-[DH]\d{{2,}})?|-T\d{{6,}}|-I\d{{3,}}(?:-N\d{{2,}})?)?"
            r"|AUD-[1-9]\d{0,17})"
        )
        missions = rf"missions/{m}(?:/analysis|/incidents\?page_size=100|/analyst/questions"
        missions += r"|/analyst/investigations/[0-9a-f]{32}/resume)?"
    else:
        evidence = missions = r"(?!)"  # matches nothing
    path = rf"/api/v1/(?:health|health/live|analyst/status|{missions}|evidence/{evidence})"
    slots = {
        "label": _LABEL,
        "n": r"\d{1,9}",
        "status": r"[1-5]\d\d",
        "seconds": r"\d{1,6}\.\d",
        "code": "(?:" + "|".join(sorted(API_ERROR_CODES)) + "|" + _HTTP_ERROR + ")",
        "provider": "(?:" + "|".join(sorted(PROVIDERS)) + "|None)",
        "model": f"(?:{_MODEL_NAME}|None)",
        "answerer": "(?:" + "|".join(sorted(PROVIDERS)) + f"|{_MODEL_NAME}|None)",
        "bool": "(?:True|False|None)",
        "number": r"(?:\d{1,3}(?:\.\d{1,20})?(?:e-\d{1,3})?|None)",
        "run_status": "(?:" + "|".join(sorted(_STATUSES)) + "|None)",
        "confidence_label": "(?:" + "|".join(sorted(_LABELS)) + "|None)",
        "problems": "(?:{0})(?:, (?:{0})){{0,9}}".format("|".join(sorted(PROBLEM_CODES))),
        "evidence_id": evidence,
    }
    return Allowlist(
        evidence=re.compile(evidence),
        path=re.compile(path),
        names=tuple(_compile(t, slots) for t in CHECK_NAMES),
        details=tuple(_compile(t, slots) for t in CHECK_DETAILS),
    )


def _int(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value) if value == value and abs(value) != float("inf") else None


def _status(value: Any) -> int | None:
    return value if _int(value) is not None and 100 <= value <= 599 else None


def _basis_line(value: Any) -> str:
    if isinstance(value, str) and any(p.fullmatch(value) for p in _BASIS):
        return value
    return "[withheld: unrecognised basis line]"


def notice_code(value: Any) -> dict[str, Any]:
    """A notice as a code, plus a known provider error code, provider or model name."""
    text = value if isinstance(value, str) else ""
    if match := _SIMPLER_RETRY.fullmatch(text):
        return {"code": "SIMPLER_RETRY_SUCCEEDED", "error_code": _choice(match[1], PROVIDER_ERROR_CODES)}
    if match := _FINALIZER.fullmatch(text):
        return {
            "code": "FINALIZER_WROTE_ANSWER",
            "error_code": _choice(match[1], PROVIDER_ERROR_CODES),
            "finalizer": _answerer(match[2]),
        }
    if text.startswith(_NO_ANSWER):
        return {"code": "NO_VALID_ANSWER"}
    if match := _RESUMED.match(text):
        return {"code": "RESUMED", "investigation_id": match[1]}
    if match := _SWITCH.search(text):
        reason = (
            "RATE_LIMIT" if "rate limit reached" in text
            else "COOLDOWN" if "cooling down" in text
            else "UNAVAILABLE" if "temporarily unavailable" in text
            else "OTHER"
        )  # fmt: skip
        to_provider = _choice(match[1].lower(), PROVIDERS)
        return {"code": "PROVIDER_SWITCH", "to_provider": to_provider, "reason": reason}
    return {"code": "OTHER"}


def investigation_record(
    label: str, question: str, answer: dict[str, Any] | None, facts: dict[str, Any], *, mission: str
) -> dict[str, Any]:
    """One question's exchange, sanitised. The question is kept only as a short hash."""
    allow = allowlist(mission)
    body = answer if isinstance(answer, dict) else {}
    response: dict[str, Any] = body["response"] if isinstance(body.get("response"), dict) else {}
    conversation: dict[str, Any] = body["conversation"] if isinstance(body.get("conversation"), dict) else {}
    record: dict[str, Any] = {
        "label": label if re.fullmatch(_LABEL, label) else WITHHELD,
        "question_sha256_12": hashlib.sha256(question.encode("utf-8")).hexdigest()[:12],
        "default_question": question in DEFAULT_QUESTIONS or question == FOLLOW_UP,
        "http_status": _status(facts.get("http_status")),
        "error_code": _api_code(facts.get("error_code")),
        "interrupted": facts.get("interrupted") is True,
        "interrupted_investigation_id": _token(facts.get("interrupted_investigation_id"), _HEX32),
        "retry_after_seconds": _number(facts.get("retry_after_seconds")),
        "resume_http_status": _status(facts.get("resume_http_status")),
        "resume_error_code": _api_code(facts.get("resume_error_code")),
        "answered": bool(response),
    }
    if not response:
        return record
    findings = [f for f in response.get("findings") or [] if isinstance(f, dict)]
    calls = [c for c in response.get("model_calls") or [] if isinstance(c, dict)]
    retrieved = [e for e in response.get("retrieved_evidence") or [] if isinstance(e, dict)]
    removed: list[Any] = (
        response["removed_citations"] if isinstance(response.get("removed_citations"), list) else []
    )
    limitations: list[Any] = response["limitations"] if isinstance(response.get("limitations"), list) else []
    record.update(
        {
            "investigation_id": _token(response.get("investigation_id"), _HEX32),
            "conversation_id": _token(
                response.get("conversation_id") or conversation.get("conversation_id"), _HEX32
            ),
            "status": _choice(response.get("status"), _STATUSES),
            "resumable": response.get("resumable") is True,
            "final_answer_provider": _answerer(response.get("final_answer_provider")),
            "model": _model_name(response.get("model")),
            "model_calls": [
                {
                    "stage": _token(c.get("stage"), _STAGE),
                    "provider": _choice(c.get("provider"), PROVIDERS),
                    "model": _model_name(c.get("model")),
                    "duration_ms": _int(c.get("duration_ms")),
                }
                for c in calls[:20]
            ],
            "rounds": _int(response.get("rounds")),
            "round_limit_reached": any(
                isinstance(lim, str) and lim.startswith(ROUND_LIMIT_PREFIX) for lim in limitations
            ),
            "duration_ms": _int(response.get("duration_ms")),
            "confidence": _number(response.get("confidence")),
            "model_confidence": _number(response.get("model_confidence")),
            "confidence_label": _choice(response.get("confidence_label"), _LABELS),
            "confidence_basis": [_basis_line(b) for b in (response.get("confidence_basis") or [])[:12]],
            "findings_count": len(findings),
            "findings": [
                {
                    "severity": _choice(f.get("severity"), _SEVERITIES),
                    "severity_basis": _choice(f.get("severity_basis"), _SEVERITY_BASES),
                    "evidence_ids": allow.ids(f.get("evidence_ids"), cap=20),
                }
                for f in findings[:10]
            ],
            "cited_ids": allow.ids(response.get("evidence_ids")),
            "retrieved_ids": allow.ids([e.get("evidence_id") for e in retrieved]),
            "removed_citations_count": len(removed),
            "removed_citations": allow.ids(removed, cap=20),  # only this mission's evidence IDs
            "notices": [notice_code(n) for n in (response.get("notices") or [])[:20]],
        }
    )
    return record


def build_report(
    report: Report,
    client: Client,
    *,
    mission: str,
    options: dict[str, Any],
    started: datetime,
    finished: datetime,
    completed: bool,
    aborted_by: str | None,
) -> dict[str, Any]:
    """The whole report: only allowlisted fields (see the comment above). Checks, requests and
    citations are sanitised here, field by field; investigations were sanitised when recorded."""
    allow = allowlist(mission)
    target = urlsplit(client.base_url)
    return {
        "schema_version": REPORT_SCHEMA_VERSION,
        "classification": REPORT_CLASSIFICATION,
        "started_at": started.isoformat(timespec="seconds"),
        "finished_at": finished.isoformat(timespec="seconds"),
        "duration_seconds": round((finished - started).total_seconds(), 1),
        "target": {
            "scheme": target.scheme if target.scheme in ("http", "https") else None,
            "host": _token(target.hostname, _HOST),
            "port": target.port,
        },
        "mission": _token(mission, EVIDENCE_ID),
        "options": {
            "ask": options.get("ask") is True,
            "require_analysis": options.get("require_analysis") is True,
            "expect_provider": _choice(options.get("expect_provider"), PROVIDERS),
            "question_count": _int(options.get("question_count")),
            "custom_questions": options.get("custom_questions") is True,
            "timeout_seconds": _number(options.get("timeout_seconds")),
            "citation_limit": MAX_CITATIONS,
        },
        "result": {
            "passed": len(report.passed),
            "failed": len(report.failed),
            "skipped": len(report.skipped),
            "notes": len(report.notes),  # note text is printed only, never saved
            "exit_code": (1 if report.failed else 0) if completed else None,
            "completed": completed,
            "aborted_by": _token(aborted_by, _EXCEPTION),
        },
        "checks": [
            {
                "status": _choice(status, _CHECK_STATUSES),
                "name": allow.text(name, allow.names),
                "detail": allow.text(detail, allow.details),
            }
            for status, name, detail in report.entries
        ],
        "requests": [
            {
                "method": _choice(r.get("method"), _METHODS),
                "path": allow.text(r.get("path"), (allow.path,)),
                "auth": _choice(r.get("auth"), _AUTH),
                "status": _status(r.get("status")),
                "seconds": _number(r.get("seconds")),
                "request_id": _token(r.get("request_id"), _HEX32),
                "error_code": _api_code(r.get("error_code")),
            }
            for r in client.requests
        ],
        "investigations": list(report.investigations),
        "citations": [
            {
                "evidence_id": allow.evidence_id(c.get("evidence_id")),
                "status": _choice(c.get("status"), CITATION_STATUSES),
                "http_status": _status(c.get("http_status")),
                "error_code": _api_code(c.get("error_code")),
                "kind": _choice(c.get("kind"), EVIDENCE_KINDS),
                "problems": [p for p in c.get("problems") or [] if p in PROBLEM_CODES],
            }
            for c in report.citations
        ],
    }


def write_report(path: Path, data: dict[str, Any]) -> None:
    """Write ``data`` as JSON to ``path`` atomically, never over an existing file.

    Serialised first (nothing touches the disk if that fails), written to a temporary file in
    the same directory (mode 0600 on POSIX), flushed to disk, then linked into place: the link
    fails if ``path`` exists, so a report appearing meanwhile is never overwritten. Windows
    without hard links falls back to ``os.rename``, which also refuses an existing target. The
    temporary file is always removed. Raises ``FileExistsError`` or ``OSError``."""
    text = json.dumps(data, indent=2, allow_nan=False) + "\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=".smoke-report-", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        try:
            os.link(temporary, path)
        except FileExistsError:
            raise
        except OSError:
            if os.name != "nt":
                raise
            os.rename(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def _report_path(value: str) -> Path:
    path = Path(value)
    if path.suffix.lower() != ".json":
        raise SystemExit("--report: give a .json file path, e.g. smoke-reports/smoke-<date>.json")
    if path.exists() or path.is_symlink():
        raise SystemExit(f"--report: {path} already exists; reports are never overwritten")
    return path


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
    parser.add_argument(
        "--require-analysis",
        action="store_true",
        help="fail (instead of skip) when the mission was never analysed (404 ANALYSIS_NOT_FOUND)",
    )
    parser.add_argument(
        "--report",
        metavar="PATH",
        help="also save a PRIVATE JSON report (a new .json file; never overwritten). "
        "Use smoke-reports/, which git ignores",
    )
    args = parser.parse_args(argv)
    if not args.base_url:
        parser.error("set AEGIS_SMOKE_BASE_URL or pass --base-url")
    key = (os.environ.get("AEGIS_SMOKE_API_KEY") or os.environ.get("AEGIS_API_KEY") or "").strip()
    if not key:
        parser.error("set AEGIS_SMOKE_API_KEY (the operator key); it is never printed")
    report_path = _report_path(args.report) if args.report else None  # refused before any request
    client = Client(_base_url(args.base_url), key, timeout=args.timeout)
    questions = args.question or list(DEFAULT_QUESTIONS)
    report = Report()
    started = datetime.now(UTC)
    completed, aborted_by, saved = False, None, True
    try:
        run(
            client,
            mission=args.mission,
            ask_questions=args.ask,
            questions=questions,
            expect_provider=args.expect_provider or None,
            require_analysis=args.require_analysis,
            report=report,
        )
        completed = True
    except BaseException as exc:  # saved below, then re-raised unchanged
        aborted_by = type(exc).__name__
        raise
    finally:
        if report_path is not None:
            options = {
                "ask": args.ask,
                "require_analysis": args.require_analysis,
                "expect_provider": args.expect_provider or None,
                "question_count": len(questions),
                "custom_questions": bool(args.question),
                "timeout_seconds": args.timeout,
            }
            data = build_report(
                report,
                client,
                mission=args.mission,
                options=options,
                started=started,
                finished=datetime.now(UTC),
                completed=completed,
                aborted_by=aborted_by,
            )
            saved = _save_report(report_path, data)
    print(f"\n{len(report.passed)} passed, {len(report.failed)} failed, {len(report.skipped)} skipped")
    for line in report.failed:
        print("  FAILED: " + line)
    for line in report.skipped:
        print("  SKIPPED: " + line)
    if not saved:
        return 1
    return 1 if report.failed else 0


def _save_report(path: Path, data: dict[str, Any]) -> bool:
    try:
        write_report(path, data)
    except FileExistsError:
        print(f"REPORT NOT WRITTEN: {path} appeared during the run; it was not overwritten", flush=True)
        return False
    except (OSError, ValueError) as exc:
        print(f"REPORT NOT WRITTEN: {type(exc).__name__}", flush=True)
        return False
    print(f"REPORT written to {path} (private: do not publish or commit)", flush=True)
    return True


if __name__ == "__main__":
    sys.exit(main())
