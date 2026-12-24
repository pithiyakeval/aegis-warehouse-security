"""Evidence quality through the whole path (database -> services -> tools -> agent -> answer),
telemetry summaries and correlation quality, severity from stored levels, and confidence
calibration (hardening, 2026-12-10)."""

from __future__ import annotations

import json
from collections.abc import Sequence
from typing import Any

import pytest

from aegis.application.analyst.agent import CAP_SIMULATED, InvestigationAgent
from aegis.application.analyst.tools import _relation, telemetry_snippet
from aegis.domain.llm import ChatMessage

DEMO = "AEGIS-DEMO-001"
F_VAN, I_VAN = f"{DEMO}-F012811", f"{DEMO}-I001"
H_VAN = f"{F_VAN}-H01"
T_VAN = f"{DEMO}-T000015"  # the telemetry matched to the van frame (APPROXIMATE, recorded 7 s earlier)
PLACEHOLDER = "Retrieved by a tool."


def finding(ids: list[str], severity: str = "HIGH", **extra: Any) -> dict[str, Any]:
    return {
        "title": "t",
        "explanation": "e",
        "severity": severity,
        "occurred_at": None,
        "evidence_ids": ids,
        **extra,
    }


def ask(make_agent: Any, kit: Any, steps: Sequence[Any], final: Any) -> Any:
    agent, _ = make_agent(steps, final)
    response, _ = agent.ask(DEMO, "What happened?")
    return response


# ---------------------------------------------------------------- telemetry summaries (units)
def test_a_telemetry_summary_states_every_stored_value_and_its_time_basis() -> None:
    row = {
        "telemetry_id": f"{DEMO}-T000020",
        "timestamp": "2026-12-08T00:39:30",
        "location": "Gate B",
        "battery_pct": 31.45,
        "altitude_m": 38.0,
        "latitude": 18.53058,
        "longitude": 73.85112,
        "speed_mps": 5.0,
        "heading_deg": 120.0,
        "missing_fields": [],
    }
    s = telemetry_snippet(row, mission_id=DEMO, data_origin="simulated")
    assert s.kind == "TELEMETRY" and s.occurred_at == "2026-12-08T00:39:30"
    for text in (
        "(site-local)",
        "over Gate B",
        "battery 31.45%",
        "altitude 38 m",
        "speed 5 m/s",
        "heading 120 deg",
        "position 18.53058, 73.85112",
        "Data origin: simulated",
        "does not identify any person or vehicle",
    ):
        assert text in s.summary, text
    assert s.details["time_basis"].startswith("site-local") and s.details["mission_id"] == DEMO
    assert s.details["battery_pct"] == 31.45 and s.details["correlation"] is None


def test_missing_telemetry_values_are_named_never_invented() -> None:
    row = {
        "telemetry_id": f"{DEMO}-T000001",
        "timestamp": "2026-12-08T00:30:00",
        "location": None,
        "battery_pct": None,
        "altitude_m": 20.0,
        "latitude": None,
        "longitude": None,
        "speed_mps": None,
        "heading_deg": None,
        "missing_fields": ["latitude", "longitude", "battery_pct", "speed_mps", "heading_deg"],
    }
    s = telemetry_snippet(row)
    assert "zone not reported" in s.summary and "altitude 20 m" in s.summary
    assert "Not recorded: position, battery, speed, heading." in s.summary
    assert "battery " + "0" not in s.summary and "%" not in s.summary
    assert s.details["battery_pct"] is None and s.details["latitude"] is None
    assert set(s.details["missing_fields"]) == {
        "latitude",
        "longitude",
        "battery_pct",
        "speed_mps",
        "heading_deg",
    }


@pytest.mark.parametrize(
    ("link", "expected"),
    [
        (
            {"quality": "EXACT", "telemetry_id": "x", "offset_seconds": 0.0},
            "EXACT: recorded at the frame's time",
        ),
        (
            {"quality": "APPROXIMATE", "telemetry_id": "x", "offset_seconds": -7.0},
            "APPROXIMATE: recorded 7 s before",
        ),
        (
            {"quality": "APPROXIMATE", "telemetry_id": "x", "offset_seconds": 3.5},
            "APPROXIMATE: recorded 3.5 s after",
        ),
        ({"quality": "MISSING", "telemetry_id": None, "offset_seconds": None}, "(MISSING)"),
        (
            {"quality": "EXACT", "telemetry_id": "x", "offset_seconds": 0, "location_conflict": True},
            "DIFFERENT zones",
        ),
    ],
)
def test_correlation_quality_is_distinguished(link: dict[str, Any], expected: str) -> None:
    assert expected in _relation(link)


# ---------------------------------------------------------------- the whole path
def test_a_cited_frame_telemetry_record_carries_its_stored_values_and_correlation(
    make_agent: Any, kit: Any
) -> None:
    """The live problem: telemetry found through a frame search was summarised as "Retrieved by a tool."."""
    r = ask(
        make_agent,
        kit,
        [[("search_frames", {"query": "van", "location": "Gate A"})]],
        kit.answer([finding([F_VAN, T_VAN], severity="MEDIUM")]),
    )
    ref = next(e for e in r.findings[0].evidence if e.evidence_id == T_VAN)
    assert ref.kind == "TELEMETRY" and ref.origin == "STORED_RECORD" and ref.summary != PLACEHOLDER
    assert ref.occurred_at == "2026-12-08T00:37:00"
    assert "Matched to frame " + F_VAN + " (APPROXIMATE: recorded 7 s before the frame)" in ref.summary
    assert ref.details["correlation"] == {
        "frame_id": F_VAN,
        "quality": "APPROXIMATE",
        "offset_seconds": -7.0,
        "location_conflict": False,
    }
    assert ref.details["battery_pct"] is not None and ref.details["data_origin"] == "simulated"


def test_an_id_no_tool_described_is_described_from_its_stored_record(make_agent: Any, kit: Any) -> None:
    """search_incidents lists rule-hit IDs without describing them; a citation of one is resolved."""
    r = ask(make_agent, kit, [[("search_incidents", {"location": "Gate A"})]], kit.answer([finding([H_VAN])]))
    (ref,) = r.findings[0].evidence
    assert ref.kind == "RULE_HIT" and ref.origin == "AUTOMATED_ANALYSIS"
    assert ref.summary.startswith("HIGH rule 3 (Unknown vehicle after hours)") and I_VAN in ref.summary
    assert ref.occurred_at == "2026-12-08T00:37:07"


def test_the_placeholder_never_reaches_an_answer(make_agent: Any, kit: Any) -> None:
    def cite_everything(messages: Sequence[ChatMessage]) -> str:
        ids = [i for i in kit.ids_in(kit.tool_texts(messages)) if i != DEMO][:20]
        return kit.answer([finding(ids)])

    r = ask(
        make_agent,
        kit,
        [
            [
                ("search_frames", {"query": "van"}),
                ("get_mission_timeline", {"limit": 25}),
                ("search_incidents", {}),
            ]
        ],
        cite_everything,
    )
    assert r.findings and len(r.findings[0].evidence) > 10
    assert PLACEHOLDER not in r.model_dump_json()
    assert all(
        e.kind in {"FRAME", "TELEMETRY", "DETECTION", "RULE_HIT", "INCIDENT", "NOTIFICATION", "MISSION"}
        for e in r.findings[0].evidence
    )
    assert {e.kind for e in r.retrieved_evidence} >= {"FRAME", "TELEMETRY", "INCIDENT"}


def test_telemetry_is_never_presented_as_identity(make_agent: Any, kit: Any) -> None:
    r = ask(
        make_agent,
        kit,
        [[("search_telemetry", {"around_time": "2026-12-08T00:37:07"})]],
        lambda m: kit.answer(
            [
                finding(
                    [kit.tool_json(m, "search_telemetry")[0]["telemetry"][0]["telemetry_id"]],
                    severity="CRITICAL",
                )
            ]
        ),
    )
    (f,) = r.findings
    assert f.severity == "INFO" and f.severity_basis == "MODEL_ASSESSMENT" and f.model_severity == "CRITICAL"
    assert "does not identify any person or vehicle" in f.evidence[0].summary
    assert r.confidence <= 0.5 and any("only on telemetry" in b for b in r.confidence_basis)


# ---------------------------------------------------------------- severity from stored levels
def test_a_finding_about_an_incident_takes_the_incidents_stored_level(make_agent: Any, kit: Any) -> None:
    r = ask(
        make_agent,
        kit,
        [[("get_incident_details", {"incident_id": I_VAN})]],
        kit.answer([finding([I_VAN, F_VAN], severity="CRITICAL")]),
    )
    (f,) = r.findings
    assert (f.severity, f.severity_basis, f.model_severity, f.incident_ids) == (
        "HIGH",
        "INCIDENT_LEVEL",
        "CRITICAL",
        [I_VAN],
    )
    assert any("was set to HIGH" in lim and "model said CRITICAL" in lim for lim in r.limitations)


def test_a_frame_only_finding_cannot_exceed_medium(make_agent: Any, kit: Any) -> None:
    r = ask(
        make_agent,
        kit,
        [[("search_frames", {"query": "van"})]],
        kit.answer([finding([F_VAN], severity="HIGH")]),
    )
    (f,) = r.findings
    assert (f.severity, f.severity_basis, f.model_severity) == ("MEDIUM", "MODEL_ASSESSMENT", "HIGH")


def test_a_matching_severity_is_left_alone(make_agent: Any, kit: Any) -> None:
    r = ask(
        make_agent, kit, [[("get_incident_details", {"incident_id": I_VAN})]], kit.answer([finding([I_VAN])])
    )
    (f,) = r.findings
    assert (f.severity, f.model_severity) == ("HIGH", None)
    assert not any("was set to" in lim for lim in r.limitations)


# ---------------------------------------------------------------- confidence calibration
def test_the_reported_095_on_a_simulated_mission_is_capped_and_explained(make_agent: Any, kit: Any) -> None:
    """Reproduces the live baseline: 0.95 despite substantial limitations, on simulated data."""
    limitations = [
        "Descriptions are text, not video.",
        "No access-control data.",
        "Telemetry is approximate.",
    ]
    r = ask(
        make_agent,
        kit,
        [[("get_incident_details", {"incident_id": I_VAN})]],
        kit.answer([finding([I_VAN, F_VAN])], confidence=0.95, limitations=limitations),
    )
    assert r.simulated is True and r.model_confidence == 0.95
    assert r.confidence == CAP_SIMULATED and r.confidence_label == "MODERATE"
    assert r.confidence_basis[0] == "The model stated 0.95."
    assert any("simulated" in b for b in r.confidence_basis)


def test_without_simulation_the_models_own_limitations_lower_its_ceiling(
    make_agent: Any, kit: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(InvestigationAgent, "_simulated", staticmethod(lambda results: False))
    two = kit.answer([finding([I_VAN])], confidence=0.95, limitations=["a", "b"])
    r = ask(make_agent, kit, [[("get_incident_details", {"incident_id": I_VAN})]], two)
    assert r.confidence == 0.8 and r.confidence_label == "HIGH"  # 0.9 - 2 x 0.05
    none = kit.answer([finding([I_VAN])], confidence=0.95)
    r = ask(make_agent, kit, [[("get_incident_details", {"incident_id": I_VAN})]], none)
    assert r.confidence == 0.95 and r.confidence_basis == ["The model stated 0.95."]


def test_an_unrecovered_tool_failure_caps_confidence(make_agent: Any, kit: Any) -> None:
    steps = [[("get_incident_details", {"incident_id": I_VAN}), ("get_frame_details", {"frame_id": "nope"})]]
    r = ask(make_agent, kit, steps, kit.answer([finding([I_VAN])], confidence=0.69))
    assert r.confidence == 0.6 and any("incomplete" in b for b in r.confidence_basis)


def test_no_findings_means_low_confidence(make_agent: Any, kit: Any) -> None:
    r = ask(make_agent, kit, [[("search_incidents", {})]], kit.answer([], confidence=0.9))
    assert r.confidence == 0.5 and r.findings == []


def test_recommendations_on_simulated_data_are_labelled_as_an_exercise(make_agent: Any, kit: Any) -> None:
    r = ask(
        make_agent,
        kit,
        [[("get_incident_details", {"incident_id": I_VAN})]],
        kit.answer([finding([I_VAN])], recommendations=["Check the gate log."]),
    )
    assert r.recommendations_scope == "SIMULATED_EXERCISE"
    assert any("SIMULATED exercise" in lim and "not operational instructions" in lim for lim in r.limitations)
    quiet = ask(make_agent, kit, [[("search_incidents", {})]], kit.answer([finding([I_VAN])]))
    assert quiet.recommendations_scope == "NONE"


def test_every_origin_is_labelled(make_agent: Any, kit: Any) -> None:
    r = ask(
        make_agent,
        kit,
        [[("get_frame_details", {"frame_id": F_VAN})]],
        kit.answer([finding([F_VAN, f"{F_VAN}-D01", H_VAN, T_VAN])]),
    )
    origins = {e.kind: e.origin for e in r.findings[0].evidence}
    assert origins == {
        "FRAME": "STORED_RECORD",
        "TELEMETRY": "STORED_RECORD",
        "DETECTION": "AUTOMATED_ANALYSIS",
        "RULE_HIT": "AUTOMATED_ANALYSIS",
    }
    payload = json.loads(r.model_dump_json())
    assert payload["generated_by"].startswith("language model (interpretation)")


@pytest.mark.parametrize("repair", [True, False])
def test_prose_is_never_a_citation(make_agent, kit, repair):
    prose = kit.answer([], answer=f"See {I_VAN}")
    response = ask(
        make_agent, kit, [[("get_incident_details", {"incident_id": I_VAN})]],
        [prose, kit.answer([finding([I_VAN])]) if repair else prose],
    )
    assert I_VAN in {ref.evidence_id for ref in response.retrieved_evidence}
    assert response.evidence_ids == ([I_VAN] if repair else [])
    assert len([c for c in response.model_calls if c.stage == "final answer"]) == 2


def test_retrieved_but_unresolvable_is_not_validated(make_agent, kit, monkeypatch):
    agent, _ = make_agent(
        [[("get_incident_details", {"incident_id": I_VAN})]],
        kit.answer([finding([I_VAN])]),
    )
    monkeypatch.setattr(type(agent._tools), "exists", lambda *args: False)
    response, _ = agent.ask(DEMO, "What happened?")
    assert I_VAN in {ref.evidence_id for ref in response.retrieved_evidence}
    assert I_VAN in response.removed_citations
    assert not response.evidence_ids
