"""Structured analyst answers, the tool trace, and the follow-up conversation.

Two kinds of content are kept apart:
- STORED FACTS: ``EvidenceRef`` entries, ``incidents`` and the tool trace come from tool
  results (database records), never from the model;
- INTERPRETATION: ``answer``, ``summary``, finding explanations and recommendations are
  written by the language model and are validated against the retrieved evidence.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

Severity = Literal["CRITICAL", "HIGH", "MEDIUM", "LOW", "INFO"]
MAX_FINDINGS = 6
MAX_RECOMMENDATIONS = 6


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


# ---------------------------------------------------------------- what the model must return
class FindingDraft(_Model):
    title: str = Field(max_length=160)
    explanation: str = Field(max_length=1200)
    severity: Severity
    occurred_at: str | None = Field(default=None, description="Site-local time taken from the evidence")
    evidence_ids: list[str] = Field(default_factory=list, max_length=20)


class AnswerDraft(_Model):
    """The JSON shape the model is asked to produce for its final answer."""

    answer: str = Field(max_length=3000)
    summary: str = Field(max_length=600)
    findings: list[FindingDraft] = Field(default_factory=list, max_length=MAX_FINDINGS)
    recommendations: list[str] = Field(default_factory=list, max_length=MAX_RECOMMENDATIONS)
    limitations: list[str] = Field(default_factory=list, max_length=8)
    confidence: float = Field(ge=0, le=1)


# ---------------------------------------------------------------- what the agent returns
class EvidenceRef(_Model):
    """A stored fact behind a cited ID, as retrieved by a tool (not written by the model)."""

    evidence_id: str
    kind: str
    occurred_at: str | None
    summary: str


class Finding(_Model):
    title: str
    explanation: str  # model interpretation
    severity: Severity
    occurred_at: str | None  # verified against retrieved timestamps, else None
    evidence_ids: list[str]  # every ID verified to exist in the retrieved evidence
    evidence: list[EvidenceRef]  # the stored facts behind those IDs


class ToolExecution(_Model):
    round: int
    tool: str
    arguments: dict[str, Any]
    ok: bool
    error: str | None = None
    evidence_count: int = 0
    duration_ms: int = 0
    requested_by: Literal["model", "agent"] = "model"


class AgentResponse(_Model):
    mission_id: str
    question: str
    answer: str
    summary: str
    findings: list[Finding]
    incidents: list[dict[str, Any]]  # stored incident records retrieved during the investigation
    evidence_ids: list[str]  # all verified IDs cited by the answer
    recommendations: list[str]
    tools_used: list[str]
    tool_trace: list[ToolExecution]
    limitations: list[str]
    confidence: float = Field(ge=0, le=1)
    model: str
    rounds: int
    removed_citations: list[str] = Field(default_factory=list)  # cited by the model but not in evidence
    # How the answer was produced, e.g. "Groq rate limit reached. Continuing investigation with
    # Gemini." Operational notes from the model provider layer; never evidence or interpretation.
    notices: list[str] = Field(default_factory=list)
    generated_by: str = "language model (interpretation) over stored AEGIS evidence (facts)"


# ---------------------------------------------------------------- follow-up context
class ConversationTurn(_Model):
    question: str
    summary: str
    findings: list[dict[str, Any]] = Field(default_factory=list)  # title, severity, occurred_at, evidence_ids
    evidence_ids: list[str] = Field(default_factory=list)


class Conversation(_Model):
    """Follow-up context for one mission. Cited IDs are re-verified on every turn."""

    mission_id: str
    turns: list[ConversationTurn] = Field(default_factory=list, max_length=20)

    def with_turn(self, response: AgentResponse, keep: int = 6) -> Conversation:
        turn = ConversationTurn(
            question=response.question,
            summary=response.summary,
            findings=[
                {
                    "title": f.title,
                    "severity": f.severity,
                    "occurred_at": f.occurred_at,
                    "evidence_ids": f.evidence_ids,
                }
                for f in response.findings
            ],
            evidence_ids=response.evidence_ids,
        )
        return Conversation(mission_id=self.mission_id, turns=[*self.turns, turn][-keep:])
