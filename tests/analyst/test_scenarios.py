"""The four demonstration scenarios, end to end with a scripted model over the real evidence.

The scripted model is not given any answer. Like a real model, each step decides from the
tool results it was sent (which incident to open, which IDs to cite, which severity to use),
and the assertions check the result against the stored records. The same scenarios were also
run against the real local model; see docs/DEMO_SCENARIOS.md.
"""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Sequence
from typing import Any

from aegis.domain.llm import ChatMessage

DEMO = "AEGIS-DEMO-001"
RANK = {"CRITICAL": 4, "HIGH": 3, "MEDIUM": 2, "LOW": 1, "INFO": 0}


def results(messages: Sequence[ChatMessage], name: str) -> list[dict[str, Any]]:
    return [json.loads(m.content) for m in messages if m.role == "tool" and m.tool_name == name]


def draft(findings: list[dict[str, Any]], **fields: Any) -> str:
    return json.dumps(
        {
            "answer": fields.pop("answer", "See the findings."),
            "summary": "Summary.",
            "findings": findings,
            "recommendations": fields.pop("recommendations", []),
            "limitations": fields.pop("limitations", []),
            "confidence": 0.8,
            **fields,
        }
    )


# ---------------------------------------------------------------- A: Gate A investigation
def open_gate_incidents(messages: Sequence[ChatMessage]) -> Any:
    found = results(messages, "search_incidents")[-1]["incidents"]
    return [("get_incident_details", {"incident_id": i["incident_id"]}) for i in found] or "READY"


def gate_answer(messages: Sequence[ChatMessage]) -> str:
    findings = []
    for dossier in results(messages, "get_incident_details"):
        incident = dossier["incident"]
        cited = [incident["incident_id"], *[f["frame_id"] for f in dossier["frames"]][:2]]
        findings.append(
            {
                "title": incident["title"],
                "explanation": incident["reason"],
                "severity": incident["level"],
                "occurred_at": incident["opened_at"],
                "evidence_ids": cited,
            }
        )
    return draft(findings)


def test_scenario_a_gate_a_investigation(make_agent: Any) -> None:
    agent, _ = make_agent(
        [
            [
                ("search_frames", {"query": "vehicle", "location": "Gate A"}),
                ("search_incidents", {"location": "Gate A"}),
            ],
            open_gate_incidents,
        ],
        gate_answer,
    )
    r, _ = agent.ask(DEMO, "Investigate Gate A. What happened there, when, and how serious was it?")
    assert [t.tool for t in r.tool_trace] == [
        "get_mission_summary",
        "search_frames",
        "search_incidents",
        "get_incident_details",
    ]
    (finding,) = r.findings
    assert finding.severity == "HIGH" and finding.occurred_at == "2026-12-08T00:37:07"
    assert {e.kind for e in finding.evidence} == {"INCIDENT", "FRAME"}
    assert all(e.evidence_id.startswith(DEMO) for e in finding.evidence)
    assert [i["incident_id"] for i in r.incidents] == [f"{DEMO}-I001"] and r.incidents[0][
        "location"
    ] == "Gate A"
    assert r.removed_citations == []  # nothing invented


# ---------------------------------------------------------------- B: repeated descriptions
def repeated_answer(messages: Sequence[ChatMessage]) -> str:
    frames = [f for r in results(messages, "search_frames") for f in r["frames"]]
    by_text = Counter(f["description"] for f in frames)
    findings = []
    for text, count in by_text.most_common(2):
        ids = [f["frame_id"] for f in frames if f["description"] == text]
        findings.append(
            {
                "title": f"Description seen {count} time(s)",
                "severity": "INFO",
                "explanation": "The same text description recurs; this does not establish identity.",
                "occurred_at": next(f["timestamp"] for f in frames if f["description"] == text),
                "evidence_ids": ids,
            }
        )
    return draft(findings, limitations=["Descriptions are text; identity cannot be confirmed."])


def test_scenario_b_repeated_descriptions_without_identity_claims(make_agent: Any) -> None:
    agent, _ = make_agent(
        [[("search_frames", {"query": "vehicle"}), ("search_frames", {"query": "person"})]], repeated_answer
    )
    r, _ = agent.ask(DEMO, "Were any vehicles or people seen repeatedly during this mission?")
    searched = [t.arguments.get("query") for t in r.tool_trace if t.tool == "search_frames"]
    assert searched == ["vehicle", "person"]
    assert r.findings and all(e.kind == "FRAME" for f in r.findings for e in f.evidence)
    for f in r.findings:  # every cited frame really has that description
        assert len({e.summary.split(": ", 1)[-1] for e in f.evidence}) == 1
        assert "identity" in f.explanation
    assert "Model note: Descriptions are text; identity cannot be confirmed." in r.limitations
    assert any("TEXT descriptions" in lim or "simulated" in lim.lower() for lim in r.limitations)


# ---------------------------------------------------------------- C: full summary
def summary_answer(messages: Sequence[ChatMessage]) -> str:
    incidents = results(messages, "search_incidents")[-1]["incidents"]
    return draft(
        [
            {
                "title": i["title"],
                "explanation": i["reason"],
                "severity": i["level"],
                "occurred_at": i["opened_at"],
                "evidence_ids": [i["incident_id"], *i["evidence_hit_ids"][:1]],
            }
            for i in incidents
        ]
    )


def test_scenario_c_mission_summary(make_agent: Any) -> None:
    agent, _ = make_agent(
        [
            [
                ("get_mission_details", {}),
                ("search_incidents", {}),
                ("get_mission_timeline", {"kinds": ["INCIDENT"]}),
            ]
        ],
        summary_answer,
    )
    r, _ = agent.ask(DEMO, "Summarise this mission: the most important events, incidents and their severity.")
    assert [f.severity for f in r.findings] == ["CRITICAL", "HIGH", "MEDIUM"]
    assert {i["incident_id"] for i in r.incidents} == {f"{DEMO}-I00{n}" for n in (1, 2, 3)}
    for f in r.findings:
        incident = next(i for i in r.incidents if i["incident_id"] == f.evidence_ids[0])
        assert f.severity == incident["level"] and f.occurred_at == incident["opened_at"]


# ---------------------------------------------------------------- D: follow-up
def open_most_serious_prior_finding(messages: Sequence[ChatMessage]) -> Any:
    prior = [json.loads(m.content) for m in messages if m.role == "assistant" and m.content.startswith("{")]
    findings = prior[-1]["findings"]
    top = max(findings, key=lambda f: RANK[f["severity"]])
    incident_id = next(i for i in top["evidence_ids"] if "-I" in i)
    return [("get_incident_details", {"incident_id": incident_id})]


def evidence_answer(messages: Sequence[ChatMessage]) -> str:
    dossier = results(messages, "get_incident_details")[-1]
    ids = [
        dossier["incident"]["incident_id"],
        *[h["hit_id"] for h in dossier["rule_hits"]],
        *[f["frame_id"] for f in dossier["frames"]],
    ]
    return draft(
        [
            {
                "title": f"Evidence for {dossier['incident']['title']}",
                "severity": dossier["incident"]["level"],
                "explanation": "The stored dossier links these records.",
                "occurred_at": None,
                "evidence_ids": ids,
            }
        ]
    )


def test_scenario_d_follow_up_on_the_most_serious_finding(make_agent: Any) -> None:
    first, _ = make_agent([[("search_incidents", {})]], summary_answer)
    _, conversation = first.ask(
        DEMO, "Summarise this mission: the most important events, incidents and their severity."
    )
    follow, _ = make_agent([open_most_serious_prior_finding], evidence_answer)
    r, conversation = follow.ask(DEMO, "Which evidence supports your most serious finding?", conversation)
    assert [t.arguments for t in r.tool_trace if t.tool == "get_incident_details"] == [
        {"incident_id": f"{DEMO}-I002"}
    ]  # the CRITICAL one, chosen from context
    (finding,) = r.findings
    assert finding.severity == "CRITICAL" and finding.occurred_at is not None  # time taken from the evidence
    kinds = Counter(e.kind for e in finding.evidence)
    assert kinds["INCIDENT"] == 1 and kinds["RULE_HIT"] >= 1 and kinds["FRAME"] >= 1
    assert r.removed_citations == [] and len(conversation.turns) == 2
