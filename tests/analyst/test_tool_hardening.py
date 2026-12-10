"""Hardening of the nine analyst tools (2026-12-10): accurate schemas, mission scope, actionable
errors, boundaries, internal failures, and proof that no tool writes to the database."""

from __future__ import annotations

import json
from collections.abc import Iterator
from typing import Any

import pytest

from aegis.application.analyst import TOOL_NAMES, AnalystTools
from aegis.application.analyst.tools import TOOLS
from aegis.bootstrap.container import (
    VideoIntelligence,
    build_analyst_tools,
    build_mission_analysis,
    build_video_intelligence,
)
from aegis.core.exceptions import DatabaseUnavailableError

DEMO = "AEGIS-DEMO-001"
OTHER = "AEGIS-SCRIPTED-DAY"
F_VAN, I_VAN = f"{DEMO}-F012811", f"{DEMO}-I001"
# The exact call a real model made in the live investigation that exposed the problem.
LIVE_CALL = ("search_incidents", {"mission_id": DEMO, "min_level": "HIGH", "limit": 5})
LIVE_ERROR = "Invalid arguments: mission_id: Extra inputs are not permitted"

VALID_CALLS: dict[str, dict[str, Any]] = {
    "search_frames": {"query": "van"},
    "get_frame_details": {"frame_id": F_VAN},
    "get_mission_details": {},
    "search_telemetry": {"around_time": "2026-12-08T00:37:07"},
    "get_mission_timeline": {"limit": 5},
    "get_correlated_evidence": {"evidence_id": I_VAN},
    "search_incidents": {},
    "get_incident_details": {"incident_id": I_VAN},
    "get_mission_summary": {},
}


def run(tools: AnalystTools, name: str, arguments: dict[str, Any], mission: str = DEMO) -> Any:
    return tools.execute(name, arguments, mission_id=mission)


# ---------------------------------------------------------------- the live regression
def test_the_live_search_incidents_call_now_succeeds(tools: AnalystTools) -> None:
    name, arguments = LIVE_CALL
    result = run(tools, name, arguments)
    assert result.ok, result.error
    assert result.error is None and LIVE_ERROR not in result.content()
    assert result.arguments == {"min_level": "HIGH", "limit": 5}  # the redundant scope argument is dropped
    assert [i["level"] for i in result.data["incidents"]] == ["CRITICAL", "HIGH"]


def test_the_live_call_with_another_mission_is_refused_and_explained(tools: AnalystTools) -> None:
    result = run(tools, "search_incidents", {"mission_id": OTHER})
    assert not result.ok and result.evidence_ids == ()
    assert "fixed to mission AEGIS-DEMO-001" in (result.error or "")
    assert "Omit mission_id" in (result.error or "")


@pytest.mark.parametrize("name", TOOL_NAMES)
def test_every_tool_tolerates_only_its_own_mission_id(tools: AnalystTools, name: str) -> None:
    same = run(tools, name, {**VALID_CALLS[name], "mission_id": DEMO})
    assert same.ok, (name, same.error)
    assert "mission_id" not in same.arguments
    other = run(tools, name, {**VALID_CALLS[name], "mission_id": OTHER})
    assert not other.ok and other.evidence_ids == () and "fixed to mission" in (other.error or "")


# ---------------------------------------------------------------- schemas say exactly what is accepted
@pytest.mark.parametrize("spec", AnalystTools.specs(), ids=lambda s: s["function"]["name"])
def test_each_schema_matches_its_argument_model(spec: dict[str, Any]) -> None:
    name = spec["function"]["name"]
    params = spec["function"]["parameters"]
    model = TOOLS[name].args
    assert params["additionalProperties"] is False  # nothing else is accepted
    assert set(params["properties"]) == set(model.model_fields)
    assert "mission_id" not in params["properties"]
    assert set(params["required"]) == {n for n, f in model.model_fields.items() if f.is_required()}
    full = model.model_json_schema()["properties"]
    for field, prop in params["properties"].items():
        source = full[field]
        variants = [v for v in source.get("anyOf", [source]) if v.get("type") != "null"]
        base = {**variants[0], **{k: v for k, v in source.items() if k != "anyOf"}} if variants else source
        for bound in ("minimum", "maximum", "maxItems"):
            assert prop.get(bound) == base.get(bound), (name, field, bound)
        if base.get("maxLength"):
            assert f"at most {base['maxLength']} characters" in prop["description"], (name, field)


def test_descriptions_state_the_mission_scope_and_argumentless_tools() -> None:
    descriptions = {s["function"]["name"]: s["function"]["description"] for s in AnalystTools.specs()}
    assert "no mission_id" in descriptions["search_incidents"]
    assert "Takes no arguments" in descriptions["get_mission_summary"]
    assert "Takes no arguments" in descriptions["get_mission_details"]
    assert "OR" in descriptions["search_telemetry"]  # around_time OR a start/end window


# ---------------------------------------------------------------- invalid, missing and boundary arguments
@pytest.mark.parametrize(
    ("name", "arguments", "ok"),
    [
        ("search_frames", {"limit": 1}, True),
        ("search_frames", {"limit": 10}, True),
        ("search_frames", {"limit": 0}, False),
        ("search_frames", {"limit": 11}, False),
        ("search_frames", {"query": "v" * 80}, True),
        ("search_frames", {"query": "v" * 81}, False),
        ("search_frames", {"location": "L" * 40}, True),
        ("search_frames", {"location": "L" * 41}, False),
        ("search_telemetry", {"around_time": "2026-12-08T00:37:07", "window_seconds": 1}, True),
        ("search_telemetry", {"around_time": "2026-12-08T00:37:07", "window_seconds": 3600}, True),
        ("search_telemetry", {"around_time": "2026-12-08T00:37:07", "window_seconds": 0}, False),
        ("search_telemetry", {"around_time": "2026-12-08T00:37:07", "window_seconds": 3601}, False),
        (
            "search_telemetry",
            {"around_time": "2026-12-08T00:37:07", "start_time": "2026-12-08T00:30:00"},
            False,
        ),
        ("get_mission_timeline", {"offset": 10_000}, True),
        ("get_mission_timeline", {"offset": 10_001}, False),
        ("get_mission_timeline", {"kinds": ["RULE_HIT"] * 10}, True),
        ("get_mission_timeline", {"kinds": ["RULE_HIT"] * 11}, False),
        ("get_frame_details", {"frame_id": "ab"}, False),
        ("get_frame_details", {"frame_id": "F" * 121}, False),
        ("get_incident_details", {}, False),
        ("get_mission_summary", {"verbose": True}, False),
    ],
)
def test_boundaries_are_enforced(tools: AnalystTools, name: str, arguments: dict[str, Any], ok: bool) -> None:
    result = run(tools, name, arguments)
    assert result.ok is ok, (arguments, result.error)
    if not ok:
        assert result.evidence_ids == () and result.error and result.error.startswith("Invalid arguments")
        assert json.loads(result.content()) == {"ok": False, "error": result.error}


def test_errors_name_the_problem_and_the_accepted_arguments(tools: AnalystTools) -> None:
    unknown = run(tools, "search_incidents", {"severity": "HIGH"}).error or ""
    assert "severity: not an argument of search_incidents" in unknown
    assert "Accepted arguments: min_level, status, location, limit." in unknown
    missing = run(tools, "get_incident_details", {}).error or ""
    assert "incident_id" in missing and "Accepted arguments: incident_id." in missing
    none = run(tools, "get_mission_summary", {"x": 1}).error or ""
    assert "takes no arguments: send {}" in none


def test_arguments_that_are_not_an_object_are_refused(tools: AnalystTools) -> None:
    result = tools.execute("search_frames", ["van"], mission_id=DEMO)  # type: ignore[arg-type]
    assert not result.ok and "JSON object" in (result.error or "") and result.arguments == {}


def test_a_failed_calls_arguments_are_clipped_in_the_trace(tools: AnalystTools) -> None:
    junk = {f"k{i}": "x" * 5000 for i in range(30)}
    result = run(tools, "search_frames", junk)
    assert not result.ok and len(result.arguments) == 10
    assert all(len(v) <= 200 for v in result.arguments.values())


# ---------------------------------------------------------------- failures never leak internals
def test_an_unexpected_failure_is_reported_without_internals(
    tools: AnalystTools, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def broken(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("near SELECT * FROM incidents WHERE x: C:/data/aegis.db")

    monkeypatch.setattr(tools._evidence, "list_incidents", broken)
    result = run(tools, "search_incidents", {})
    assert (
        not result.ok and result.error == "The tool failed with an internal error (logged); nothing was read."
    )
    assert "SELECT" not in result.content() and "aegis.db" not in result.content()
    assert any(r.getMessage() == "analyst tool failed unexpectedly" for r in caplog.records)


def test_an_unavailable_database_is_reported_actionably(
    tools: AnalystTools, monkeypatch: pytest.MonkeyPatch
) -> None:
    def down(*args: Any, **kwargs: Any) -> Any:
        raise DatabaseUnavailableError("database is locked at turso://secret-host")

    monkeypatch.setattr(tools._evidence, "incident_dossier", down)
    result = run(tools, "get_incident_details", {"incident_id": I_VAN})
    assert not result.ok and "temporarily unavailable" in (result.error or "")
    assert "secret-host" not in result.content()


# ---------------------------------------------------------------- read-only and mission isolation
@pytest.fixture
def two_missions() -> Iterator[VideoIntelligence]:
    vi = build_video_intelligence(database_path=":memory:")
    vi.load_demo_mission()
    vi.load_scripted_mission()
    build_mission_analysis(vi).analyse(DEMO)
    yield vi
    vi.close()


def _snapshot(vi: VideoIntelligence) -> dict[str, list[tuple[Any, ...]]]:
    db = vi._database
    tables = [r[0] for r in db.query("SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name")]
    return {t: [tuple(r) for r in db.query(f'SELECT * FROM "{t}"')] for t in tables}


def test_no_tool_call_writes_anything(two_missions: VideoIntelligence) -> None:
    tools = build_analyst_tools(two_missions)
    before = _snapshot(two_missions)
    calls = [
        *VALID_CALLS.items(),
        *[(n, {"mission_id": OTHER}) for n in TOOL_NAMES],
        ("search_frames", {"x": 1}),
    ]
    for name, arguments in calls:
        tools.execute(name, arguments, mission_id=DEMO)
    for evidence_id in (I_VAN, f"{F_VAN}-H01", f"{DEMO}-T000020", DEMO):
        tools.describe(evidence_id, DEMO)
    assert _snapshot(two_missions) == before


def test_searches_never_return_another_missions_evidence(two_missions: VideoIntelligence) -> None:
    tools = build_analyst_tools(two_missions)
    for name, arguments in VALID_CALLS.items():
        result = tools.execute(name, arguments, mission_id=DEMO)
        assert result.ok, (name, result.error)
        assert all(i.startswith(DEMO) for i in result.evidence_ids), name
        assert all(k.startswith(DEMO) for k in result.snippets), name


def test_describe_refuses_another_missions_evidence(two_missions: VideoIntelligence) -> None:
    tools = build_analyst_tools(two_missions)
    other_frame = f"{OTHER}-F000003"
    assert tools.describe(other_frame, OTHER) is not None
    assert tools.describe(other_frame, DEMO) is None
