"""Structured analyst answers, the tool trace, and the follow-up conversation.

Five kinds of content are kept apart and labelled:
1. STORED RECORDS: missions, frames, telemetry (``EvidenceRef.origin == "STORED_RECORD"``);
2. AUTOMATED ANALYSIS: detections read from frame text, rule hits, incidents and notifications
   produced by AEGIS's deterministic pipeline (``origin == "AUTOMATED_ANALYSIS"``);
3. MODEL INTERPRETATION: ``answer``, ``summary`` and finding explanations, written by the language
   model and validated against the retrieved evidence;
4. RECOMMENDATIONS: written by the model; ``recommendations_scope`` says whether they belong to a
   simulated exercise or are suggestions for human review (never automatic actions);
5. MISSING OR CONTRADICTORY EVIDENCE: ``limitations``.
``EvidenceRef`` entries, ``incidents`` and the tool trace come from tool results (database
records), never from the model.
"""

from __future__ import annotations

import uuid
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

Severity = Literal["CRITICAL", "HIGH", "MEDIUM", "LOW", "INFO"]
EvidenceOrigin = Literal["STORED_RECORD", "AUTOMATED_ANALYSIS"]
SeverityBasis = Literal["INCIDENT_LEVEL", "RULE_HIT_LEVEL", "MODEL_ASSESSMENT"]
InvestigationStatus = Literal["COMPLETE", "NO_VALID_ANSWER", "INTERRUPTED"]
ConfidenceLabel = Literal["NONE", "LOW", "MODERATE", "HIGH"]
RecommendationsScope = Literal["SIMULATED_EXERCISE", "FOR_HUMAN_REVIEW", "NONE"]
# Evidence kinds produced by the deterministic analysis pipeline, not recorded by the drone.
AUTOMATED_KINDS = frozenset({"DETECTION", "RULE_HIT", "INCIDENT", "NOTIFICATION"})


def origin_of(kind: str) -> EvidenceOrigin:
    return "AUTOMATED_ANALYSIS" if kind in AUTOMATED_KINDS else "STORED_RECORD"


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
    """A stored fact behind a cited ID, as retrieved by a tool (not written by the model).

    ``occurred_at`` is site-local time without a UTC offset, as stored. ``details`` holds the
    structured stored values (for telemetry: position, altitude, battery, speed, heading, the
    fields not recorded, and the correlation to a frame); absent values are never filled in.
    """

    evidence_id: str
    kind: str
    occurred_at: str | None
    summary: str
    origin: EvidenceOrigin = "STORED_RECORD"
    details: dict[str, Any] = Field(default_factory=dict)


Verification = Literal["SUPPORTED", "PARTIALLY_SUPPORTED", "CONTRADICTED", "INCONCLUSIVE"]


class Assertion(_Model):
    statement: str
    status: Verification
    explanation: str
    evidence_ids: list[str] = Field(default_factory=list)


class Claim(_Model):
    deterministic_status: Verification | None = None
    components: list[Assertion] = Field(default_factory=list)
    review_required: bool = True
    review_decision: str | None = None

    claim_id: str
    mission_id: str
    statement: str
    claimed_time: str | None
    claimed_severity: Severity
    sources: list[EvidenceRef]
    incident_ids: list[str]
    supporting_ids: list[str]
    contradicting_ids: list[str]
    conflict_fields: list[str]
    status: Verification
    explanation: str


class Finding(_Model):
    claim_id: str = ""
    verification: Verification = "INCONCLUSIVE"
    title: str
    explanation: str  # model interpretation
    # Set from the stored incident or rule-hit level when the finding cites one; otherwise the
    # model's assessment, capped (see ``severity_basis``). ``model_severity``: what the model said.
    severity: Severity
    occurred_at: str | None  # verified against retrieved timestamps, else None
    evidence_ids: list[str]  # every ID verified to exist in the retrieved evidence
    evidence: list[EvidenceRef]  # the stored facts behind those IDs
    severity_basis: SeverityBasis = "MODEL_ASSESSMENT"
    model_severity: Severity | None = None
    incident_ids: list[str] = Field(default_factory=list)  # stored incidents this finding is about


class ModelCall(_Model):
    """One language-model request: which provider and model answered (provider attribution)."""

    stage: str  # "round 1", "final answer", "final answer (simpler retry)", "final answer (finalizer)"
    provider: str | None  # "groq", "gemini", "ollama"; None when the adapter does not say
    model: str
    duration_ms: int = 0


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
    claims: list[Claim] = Field(default_factory=list)
    budget: dict[str, Any] = Field(default_factory=dict)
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
    # ---- investigation state and provenance
    investigation_id: str = ""
    conversation_id: str | None = None
    status: InvestigationStatus = "COMPLETE"
    # True: the investigation is kept, and its final answer can be written again from the same
    # evidence without re-running any tool (POST .../analyst/investigations/{id}/resume).
    resumable: bool = False
    simulated: bool | None = None  # the mission's stored ``simulated`` flag
    recommendations_scope: RecommendationsScope = "NONE"
    # ---- confidence: the model's own number, then AEGIS's deterministic caps (each explained)
    model_confidence: float | None = None
    confidence_label: ConfidenceLabel = "NONE"
    confidence_basis: list[str] = Field(default_factory=list)
    # ---- every stored record retrieved, kept even when no valid answer was written
    retrieved_evidence: list[EvidenceRef] = Field(default_factory=list)
    model_calls: list[ModelCall] = Field(default_factory=list)
    final_answer_provider: str | None = None
    duration_ms: int = 0


# ---------------------------------------------------------------- follow-up context
class ConversationTurn(_Model):
    question: str
    summary: str
    findings: list[dict[str, Any]] = Field(default_factory=list)  # title, severity, occurred_at, evidence_ids
    evidence_ids: list[str] = Field(default_factory=list)


class Conversation(_Model):
    """Follow-up context for one mission. Cited IDs are re-verified on every turn."""

    mission_id: str
    conversation_id: str = Field(
        default_factory=lambda: uuid.uuid4().hex, max_length=64, pattern=r"^[A-Za-z0-9_-]{1,64}$"
    )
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
        return Conversation(
            mission_id=self.mission_id,
            conversation_id=self.conversation_id,
            turns=[*self.turns, turn][-keep:],
        )
