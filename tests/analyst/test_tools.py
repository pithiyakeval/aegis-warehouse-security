"""The nine analyst tools: real queries through the application services, validated arguments,
evidence IDs with timestamps and provenance, bounded results, explicit missing evidence."""

from __future__ import annotations

import ast
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from aegis.application.analyst import TOOL_NAMES, AnalystTools
from aegis.application.analyst.tools import MAX_RESULT_CHARS, MAX_SEARCH_RESULTS, MAX_TIMELINE_EVENTS
from aegis.bootstrap.container import VideoIntelligence, build_analyst_tools, build_video_intelligence

DEMO = "AEGIS-DEMO-001"
F_VAN = f"{DEMO}-F012811"  # the unknown white van at Gate A, 00:37:07
I_VAN = f"{DEMO}-I001"
TOOLS_DIR = Path(__file__).resolve().parents[2] / "src" / "aegis" / "application" / "analyst"


def run(tools: AnalystTools, name: str, **arguments: Any) -> Any:
    return tools.execute(name, arguments, mission_id=DEMO)


def test_exactly_the_nine_specified_tools_are_offered(tools: AnalystTools) -> None:
    assert TOOL_NAMES == (
        "search_frames",
        "get_frame_details",
        "get_mission_details",
        "search_telemetry",
        "get_mission_timeline",
        "get_correlated_evidence",
        "search_incidents",
        "get_incident_details",
        "get_mission_summary",
    )
    specs = tools.specs()
    assert [s["function"]["name"] for s in specs] == list(TOOL_NAMES)
    for spec in specs:
        assert spec["type"] == "function" and spec["function"]["description"]
        params = spec["function"]["parameters"]
        assert params["type"] == "object" and "mission_id" not in params["properties"]  # mission is fixed


@pytest.mark.parametrize(
    ("name", "arguments"),
    [
        ("search_frames", {"query": "van", "location": "Gate A"}),
        ("get_frame_details", {"frame_id": F_VAN}),
        ("get_mission_details", {}),
        ("search_telemetry", {"around_time": "2026-12-08T00:37:07"}),
        ("get_mission_timeline", {"limit": 10}),
        ("get_correlated_evidence", {"evidence_id": I_VAN}),
        ("search_incidents", {}),
        ("get_incident_details", {"incident_id": I_VAN}),
        ("get_mission_summary", {}),
    ],
)
def test_every_tool_returns_real_evidence_with_ids_and_times(
    tools: AnalystTools, name: str, arguments: dict[str, Any]
) -> None:
    result = run(tools, name, **arguments)
    assert result.ok and result.error is None, result.error
    assert result.evidence_ids and all(i.startswith(DEMO) for i in result.evidence_ids)
    assert result.timestamps
    for evidence_id in result.evidence_ids:  # every ID names a stored record of this mission
        assert tools.exists(evidence_id, DEMO), evidence_id
    content = json.loads(result.content())  # what the model receives: bounded JSON
    assert content["ok"] is True and len(result.content()) <= MAX_RESULT_CHARS
    assert result.limitations  # provenance: simulated data is always stated


def test_frame_search_finds_the_van_at_gate_a(tools: AnalystTools) -> None:
    result = run(tools, "search_frames", query="van", location="Gate A")
    frames = result.data["frames"]
    assert frames[0]["frame_id"] == F_VAN and frames[0]["timestamp"] == "2026-12-08T00:37:07"
    assert all(f["location"] == "Gate A" for f in frames)


def test_a_category_word_searches_the_label_vocabulary(tools: AnalystTools) -> None:
    """'vehicle' must find frames that say 'van' (the descriptions never say 'vehicle')."""
    result = run(tools, "search_frames", query="vehicles", location="Gate A")
    assert "van" in result.data["search_terms"] and "truck" in result.data["search_terms"]
    assert F_VAN in result.evidence_ids


def test_frame_details_include_detections_rule_hits_and_correlated_telemetry(tools: AnalystTools) -> None:
    result = run(tools, "get_frame_details", frame_id=F_VAN)
    ids = set(result.evidence_ids)
    assert {F_VAN, f"{F_VAN}-D01", f"{F_VAN}-H01"} <= ids
    assert any("-T" in i for i in ids)  # the telemetry record correlated with the frame


def test_incident_details_are_the_stored_dossier(tools: AnalystTools) -> None:
    result = run(tools, "get_incident_details", incident_id=I_VAN)
    incident = result.data["incident"]
    assert (
        incident["incident_id"] == I_VAN and incident["level"] == "HIGH" and incident["location"] == "Gate A"
    )
    assert {F_VAN, f"{F_VAN}-H01"} <= set(result.evidence_ids)


def test_incident_search_is_sorted_by_severity_and_filterable(tools: AnalystTools) -> None:
    levels = [i["level"] for i in run(tools, "search_incidents").data["incidents"]]
    assert levels == ["CRITICAL", "HIGH", "MEDIUM"]
    gate = run(tools, "search_incidents", location="Gate A").data["incidents"]
    assert [i["incident_id"] for i in gate] == [I_VAN]
    assert [i["level"] for i in run(tools, "search_incidents", min_level="HIGH").data["incidents"]] == [
        "CRITICAL",
        "HIGH",
    ]


def test_telemetry_search_is_a_window_around_a_time(tools: AnalystTools) -> None:
    result = run(tools, "search_telemetry", around_time="2026-12-08T00:37:07", window_seconds=60)
    times = [r["timestamp"] for r in result.data["telemetry"]]
    assert times and all("2026-12-08T00:36:07" <= t <= "2026-12-08T00:38:07" for t in times)


def test_correlated_evidence_resolves_any_id_of_the_mission(tools: AnalystTools) -> None:
    result = run(tools, "get_correlated_evidence", evidence_id=f"{F_VAN}-H01")
    assert result.ok and f"{F_VAN}-H01" in result.evidence_ids


# ---------------------------------------------------------------- limits
def test_search_results_are_capped(tools: AnalystTools) -> None:
    assert len(run(tools, "search_frames", limit=MAX_SEARCH_RESULTS).data["frames"]) <= MAX_SEARCH_RESULTS
    assert (
        len(
            run(
                tools,
                "search_telemetry",
                start_time="2026-12-08T00:00:00",
                end_time="2026-12-08T02:00:00",
                limit=10,
            ).data["telemetry"]
        )
        <= 10
    )
    assert (
        len(run(tools, "get_mission_timeline", limit=MAX_TIMELINE_EVENTS).data["events"])
        <= MAX_TIMELINE_EVENTS
    )


@pytest.mark.parametrize(
    ("name", "arguments", "message"),
    [
        ("search_frames", {"limit": 11}, "limit"),
        ("search_frames", {"query": "x" * 81}, "query"),
        ("search_frames", {"mission_id": "OTHER"}, "mission_id"),  # unknown arguments refused
        ("search_frames", {"start_time": "2026-12-08T00:40:00", "end_time": "2026-12-08T00:30:00"}, "before"),
        ("search_telemetry", {"around_time": "2026-12-08T00:37:07+05:30"}, "offset"),
        ("search_telemetry", {"around_time": "yesterday"}, "around_time"),
        ("get_mission_timeline", {"limit": 26}, "limit"),
        ("get_mission_timeline", {"kinds": ["EXPLOSION"]}, "kinds"),
        ("get_frame_details", {}, "frame_id"),
        ("search_incidents", {"min_level": "URGENT"}, "min_level"),
        ("not_a_tool", {}, "Unknown tool"),
    ],
)
def test_invalid_arguments_are_rejected_without_running_a_query(
    tools: AnalystTools, name: str, arguments: dict[str, Any], message: str
) -> None:
    result = run(tools, name, **arguments)
    assert not result.ok and result.evidence_ids == () and message in (result.error or "")
    assert json.loads(result.content())["ok"] is False  # the model is told, so it can correct itself


@pytest.mark.parametrize(
    ("name", "arguments"),
    [
        ("get_frame_details", {"frame_id": f"{DEMO}-F999999"}),
        ("get_incident_details", {"incident_id": f"{DEMO}-I999"}),
        ("get_correlated_evidence", {"evidence_id": f"{DEMO}-T999999"}),
    ],
)
def test_missing_evidence_is_reported_not_invented(
    tools: AnalystTools, name: str, arguments: dict[str, Any]
) -> None:
    result = run(tools, name, **arguments)
    assert not result.ok and "not" in (result.error or "").lower() and result.evidence_ids == ()


def test_a_search_with_no_match_says_so(tools: AnalystTools) -> None:
    result = run(tools, "search_frames", query="helicopter")
    assert result.ok and result.data["frames"] == [] and result.evidence_ids == ()


def test_unknown_mission_is_not_found(tools: AnalystTools) -> None:
    result = tools.execute("get_mission_summary", {}, mission_id="NO-SUCH-MISSION")
    assert not result.ok and "NO-SUCH-MISSION" in (result.error or "")


def test_an_unanalysed_mission_states_that_incidents_do_not_exist_yet(unanalysed: VideoIntelligence) -> None:
    result = build_analyst_tools(unanalysed).execute("search_incidents", {}, mission_id=DEMO)
    assert result.ok and result.data["incidents"] == []
    assert any("not been analysed" in note for note in result.limitations)


@pytest.fixture
def two_missions() -> Iterator[VideoIntelligence]:
    vi = build_video_intelligence(database_path=":memory:")
    vi.load_demo_mission()
    vi.load_scripted_mission()
    yield vi
    vi.close()


def test_evidence_of_another_mission_is_refused(two_missions: VideoIntelligence) -> None:
    tools = build_analyst_tools(two_missions)
    other = "AEGIS-SCRIPTED-DAY-F000003"
    assert tools.exists(other, "AEGIS-SCRIPTED-DAY") and not tools.exists(other, DEMO)
    for name, arguments in [
        ("get_frame_details", {"frame_id": other}),
        ("get_correlated_evidence", {"evidence_id": other}),
    ]:
        result = tools.execute(name, arguments, mission_id=DEMO)
        assert not result.ok and "AEGIS-SCRIPTED-DAY" in (result.error or ""), name


def test_tools_never_touch_sql_directly() -> None:
    """The tools reach the database only through the application services (no SQL, no sqlite3)."""
    for path in TOOLS_DIR.glob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        imported = {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
        imported |= {n.module or "" for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
        assert not {m for m in imported if m.startswith(("sqlite3", "aegis.infrastructure"))}, path.name
        assert "SELECT " not in path.read_text(encoding="utf-8"), path.name
