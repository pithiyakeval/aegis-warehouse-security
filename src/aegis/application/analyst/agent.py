"""The bounded investigation agent: question -> tool calls -> evidence -> validated answer.

A controlled tool-calling loop (no LangGraph; it is not installed and not needed):

1. the agent retrieves the mission context itself (``get_mission_summary``);
2. the model chooses tools (native function calling); every call is validated and executed
   by ``AnalystTools`` against the application services, and its result is sent back;
3. at most ``MAX_ROUNDS`` model rounds and ``MAX_TOOL_CALLS`` tool executions per question;
4. the model writes a structured answer (JSON schema enforced by the provider);
5. the agent validates it: cited IDs must appear in the retrieved evidence, timestamps must
   match retrieved timestamps, unsupported findings are removed, a finding about a stored
   incident takes that incident's level, the confidence is capped by what the evidence can
   support, and every change is reported in ``limitations`` or ``confidence_basis``.

Stored facts (incidents, evidence snippets, the tool trace) come from tool results; the
model's text is interpretation and is labelled as such.

Failures never discard the investigation. If no language model is available after evidence was
retrieved, ``InvestigationInterruptedError`` carries the investigation so far (tool trace and
stored evidence, no interpretation); if no model writes a valid answer, the response says so and
keeps the same. In both cases, with a ``PendingInvestigations`` store, ``resume`` later writes
the final answer from the SAME evidence: no tool runs again.
"""

from __future__ import annotations

import json
import logging
import re
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from pydantic import ValidationError

from aegis.application.analyst.llm import ChatModel
from aegis.application.analyst.recovery import PendingInvestigations
from aegis.application.analyst.schemas import (
    AgentResponse,
    AnswerDraft,
    ConfidenceLabel,
    Conversation,
    EvidenceRef,
    Finding,
    InvestigationStatus,
    ModelCall,
    RecommendationsScope,
    Severity,
    SeverityBasis,
    ToolExecution,
    origin_of,
)
from aegis.application.analyst.tools import AnalystTools, EvidenceSnippet, ToolResult
from aegis.core.exceptions import (
    InvalidInputError,
    InvestigationInterruptedError,
    InvestigationNotFoundError,
    LLMResponseError,
    LLMStructuredOutputError,
    LLMTemporarilyUnavailableError,
    LLMUnavailableError,
    MissionNotFoundError,
)
from aegis.domain.llm import ChatMessage, ChatReply

log = logging.getLogger(__name__)

MAX_ROUNDS = 4
MAX_TOOL_CALLS = 8
MAX_QUESTION_CHARS = 1000
MAX_PRIOR_IDS = 60
MAX_RETRIEVED_EVIDENCE = 40  # stored records listed in ``retrieved_evidence`` (most recent kept)

# ---------------------------------------------------------------- confidence calibration
# The model's own confidence is an opinion. AEGIS caps it deterministically by what the stored
# evidence can support; each cap that applies is explained in ``confidence_basis``.
CAP_NO_FINDINGS = 0.5
CAP_SIMULATED = 0.7
CAP_TELEMETRY_ONLY = 0.5
CAP_INCOMPLETE = 0.6
CAP_NOT_INVESTIGATED = 0.4
CAP_LIMITATION_STEP = 0.05  # each limitation the model itself states lowers its ceiling...
CAP_LIMITATION_FLOOR = 0.5  # ...but never below this
LABEL_LOW, LABEL_HIGH = 0.4, 0.75  # < LOW: LOW; < HIGH: MODERATE; else HIGH

_LEVEL_RANK: dict[str, int] = {"INFO": 0, "LOW": 1, "MEDIUM": 2, "HIGH": 3, "CRITICAL": 4}
_SEVERITIES: dict[str, Severity] = {
    "INFO": "INFO",
    "LOW": "LOW",
    "MEDIUM": "MEDIUM",
    "HIGH": "HIGH",
    "CRITICAL": "CRITICAL",
}
# Highest severity a finding may have when it cites no stored incident or rule hit: frames and
# text detections can describe a situation but no rule judged it; telemetry describes only the drone.
_MODEL_SEVERITY_CAP: dict[str, Severity] = {"observation": "MEDIUM", "telemetry": "INFO"}
_EVIDENCE_KINDS = frozenset(
    {"MISSION", "FRAME", "TELEMETRY", "DETECTION", "RULE_HIT", "INCIDENT", "NOTIFICATION", "AUDIT"}
)

SYSTEM_PROMPT = (
    "You are AEGIS, an evidence-grounded drone and warehouse security analyst.\n"
    "\n"
    "Your purpose is to investigate simulated drone mission data using the tools provided.\n"
    "\n"
    "You have access only to evidence returned by your authorized tools.\n"
    "\n"
    "You MUST investigate before answering questions that require mission evidence.\n"
    "\n"
    "You MUST NOT invent observations, people, vehicles, timestamps, locations, telemetry values, "
    "incidents or alerts.\n"
    "\n"
    "You MUST NOT claim that a person or vehicle was identified unless the underlying evidence explicitly"
    " supports that description.\n"
    "\n"
    "You MUST distinguish repeated descriptions from confirmed real-world identity.\n"
    "\n"
    "You MUST NOT claim facial recognition, license-plate recognition, RFID tracking, access-control "
    "integration, police database access, or actual computer vision unless those capabilities genuinely "
    "exist and their data is available.\n"
    "\n"
    "The current AEGIS perception pipeline uses simulated text descriptions. Never represent these "
    "descriptions as actual visual recognition.\n"
    "\n"
    "For each finding:\n"
    "- Explain what the stored evidence shows.\n"
    "- Include timestamps.\n"
    "- Include supporting evidence IDs.\n"
    "- Identify missing or contradictory evidence.\n"
    "- Distinguish facts from interpretations.\n"
    "\n"
    "Use telemetry to corroborate observations where relevant. Do not infer a person's identity from "
    "drone telemetry.\n"
    "\n"
    "If evidence is insufficient, say so.\n"
    "\n"
    "If no incident is found, do not invent one.\n"
    "\n"
    "Give practical security recommendations proportionate to the evidence.\n"
    "\n"
    "Your final answer must be clear, concise and traceable to the underlying mission data."
)

OPERATING_RULES = (
    "How to work:\n"
    "- The mission under investigation is fixed; tools never need a mission ID.\n"
    "- While investigating, reply ONLY with tool calls, no prose. Call several tools at once when useful: "
    "search_frames with short keywords such as 'van' or 'person', search_incidents, get_incident_details, "
    "search_telemetry around a frame's time.\n"
    "- Incident levels and rule hits come from AEGIS's deterministic security rules, not from you.\n"
    "- Evidence IDs look like <mission>-F000123 (frame), -T000045 (telemetry), -F000123-H01 (rule hit), "
    "-I001 (incident), -I001-N01 (notification), -F000123-D01 (detection). Copy them exactly.\n"
    "- When you have enough evidence, reply with the single word READY. You will then be asked for the "
    "final answer as JSON."
)

FINAL_INSTRUCTION = (
    "Final answer format (JSON): answer (a direct answer, at most 5 sentences), summary (one sentence), "
    "findings (at most 4; each with title, explanation (at most 2 sentences), severity (CRITICAL, HIGH, "
    "MEDIUM, LOW or INFO), occurred_at (a timestamp copied exactly from the evidence, or null), evidence_ids "
    "(IDs copied exactly from tool results)), recommendations (at most 4 short, proportionate actions), "
    "limitations (what the evidence cannot show), confidence (0 to 1). Cite ONLY evidence IDs that appeared "
    "in tool results; every finding needs at least one. Use the incident level as the severity for a finding "
    "about an incident. If nothing relevant was found, say so and return no findings."
)
SYSTEM_MESSAGE = f"{SYSTEM_PROMPT}\n\n{OPERATING_RULES}\n\n{FINAL_INSTRUCTION}"
TOOL_ROUND_TOKENS = 256  # investigation rounds need tool calls, not prose

# Sent once when the provider could not GENERATE the structured answer at all (e.g. Groq's HTTP 400
# "json_validate_failed"): the same evidence, a shorter and plainer request, the same JSON schema.
SIMPLE_FINAL_INSTRUCTION = (
    "The investigation is complete and no tools can be called. Using only the evidence above, return one "
    "JSON object and nothing else, with these keys: answer (string, at most 3 sentences), summary (string, "
    "one sentence), findings (a list of at most 3 objects with title, explanation, severity (CRITICAL, HIGH, "
    "MEDIUM, LOW or INFO), occurred_at (a timestamp copied exactly from the evidence, or null) and "
    "evidence_ids (IDs copied exactly from the evidence)), recommendations (list of short strings), "
    "limitations (list of short strings), confidence (number from 0 to 1). Keep every text short. If the "
    "evidence does not support a finding, return an empty findings list."
)

NUDGE = (
    "You have not called any tool yet. Investigate first: call the tools that retrieve the evidence this "
    "question needs, then answer."
)

# Shown in ``limitations`` when the investigation stopped because it used every model round, not
# because the model said it had enough evidence. The smoke report recognises it by its start.
ROUND_LIMIT_NOTE = (
    "The investigation reached its round limit ({rounds} model rounds per question) before the model "
    "said it had enough evidence; the answer was written from the evidence retrieved by then."
)
FINAL_ANSWER_ATTEMPTS = 2  # structured requests on the investigating model before recovery takes over

_ID_IN_TEXT = re.compile(
    r"\b[A-Za-z0-9][A-Za-z0-9_.]*(?:-[A-Za-z0-9_.]+)*-[FTI]\d{3,9}(?:-[HDN]\d{2,3})?\b"
    r"|\bAUD-\d+\b"
)
_TIME_KEYS = ("timestamp", "occurred_at", "opened_at", "last_seen", "closed_at")


def _normalise_time(value: str | None) -> str | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.strip().replace(" ", "T"))
    except ValueError:
        return None
    return parsed.replace(tzinfo=None).isoformat(timespec="seconds")


def _dedupe(items: list[str]) -> list[str]:
    return list(dict.fromkeys(i for i in items if i))


def _label(confidence: float) -> ConfidenceLabel:
    if confidence <= 0:
        return "NONE"
    if confidence < LABEL_LOW:
        return "LOW"
    return "MODERATE" if confidence < LABEL_HIGH else "HIGH"


@dataclass
class InvestigationState:
    """Everything an investigation has gathered: enough to write (or re-write) its final answer
    without running any tool again. Never persisted; see ``PendingInvestigations``."""

    investigation_id: str
    mission_id: str
    question: str
    conversation: Conversation
    messages: list[ChatMessage]
    results: list[ToolResult] = field(default_factory=list)
    trace: list[ToolExecution] = field(default_factory=list)
    prior_ids: set[str] = field(default_factory=set)
    prior_snippets: dict[str, EvidenceSnippet] = field(default_factory=dict)
    notices: list[str] = field(default_factory=list)
    model_calls: list[ModelCall] = field(default_factory=list)
    rounds: int = 0
    tool_calls: int = 0
    budget_note: str | None = None
    round_limit_note: str | None = None  # set when every model round was used (``ROUND_LIMIT_NOTE``)
    stop_reason: str | None = None  # why the tool rounds ended: "ready", "tool_budget" or "round_limit"
    interruption: str | None = None  # why the investigation stopped early, if it did
    started: float = field(default_factory=time.monotonic)

    @property
    def context(self) -> dict[str, Any]:
        """Correlation fields for every log line of this investigation (no question text, no keys)."""
        return {
            "investigation_id": self.investigation_id,
            "mission_id": self.mission_id,
            "conversation_id": self.conversation.conversation_id,
        }


Pending = PendingInvestigations[InvestigationState]


class InvestigationAgent:
    def __init__(
        self,
        model: ChatModel,
        tools: AnalystTools,
        *,
        max_rounds: int = MAX_ROUNDS,
        max_tool_calls: int = MAX_TOOL_CALLS,
        finalizer: ChatModel | None = None,
        pending: Pending | None = None,
    ) -> None:
        """``finalizer``: a second model that may write ONLY the final answer, from the same
        retrieved evidence, when ``model`` cannot generate the structured answer even on a
        simpler retry (``LLMStructuredOutputError``). It is never offered tools.

        ``pending``: where interrupted or unanswered investigations are kept for ``resume``.
        Without it they are still returned (never discarded) but cannot be resumed."""
        self._model = model
        self._tools = tools
        self._max_rounds = max_rounds
        self._max_calls = max_tool_calls
        self._finalizer = finalizer
        self._pending = pending

    @property
    def model_name(self) -> str:
        return self._model.name

    # ------------------------------------------------------------------ public
    def ask(
        self, mission_id: str, question: str, conversation: Conversation | None = None
    ) -> tuple[AgentResponse, Conversation]:
        question = (question or "").strip()
        if not question:
            raise InvalidInputError("Type a question first.")
        if len(question) > MAX_QUESTION_CHARS:
            raise InvalidInputError(f"The question is too long (max {MAX_QUESTION_CHARS} characters).")
        if conversation is None or conversation.mission_id != mission_id:
            conversation = Conversation(mission_id=mission_id)

        state = InvestigationState(
            investigation_id=uuid.uuid4().hex,
            mission_id=mission_id,
            question=question,
            conversation=conversation,
            messages=[],
        )
        context = self._tools.execute("get_mission_summary", {}, mission_id=mission_id)
        if not context.ok:
            raise MissionNotFoundError(mission_id)
        self._record(state, context, round_no=0, requested_by="agent")
        log.info(
            "analyst investigation started",
            extra={
                **state.context,
                "question_chars": len(question),
                "follow_up_turns": len(conversation.turns),
            },
        )

        state.prior_ids, state.prior_snippets = self._verified_prior(conversation, mission_id)
        state.messages = self._opening(mission_id, question, conversation, context)
        try:
            self._investigate(state)
        except LLMTemporarilyUnavailableError as exc:
            if state.tool_calls == 0:  # only the context summary: nothing worth keeping
                log.warning(
                    "analyst investigation failed before any evidence was requested",
                    extra={**state.context, "error_type": type(exc).__name__},
                )
                raise
            raise self._interrupted(state, exc, stage="investigation") from exc
        return self._conclude(state)

    def resume(self, mission_id: str, investigation_id: str) -> tuple[AgentResponse, Conversation]:
        """Write the final answer of a kept investigation from its ALREADY retrieved evidence.

        No tool runs and nothing is re-read. ``InvestigationNotFoundError`` when nothing is kept
        under this ID for this mission (expired, resumed already, or another process).
        """
        state = self._pending.take(investigation_id, mission_id) if self._pending is not None else None
        if state is None:
            raise InvestigationNotFoundError(
                f"No interrupted investigation {investigation_id} is kept for mission {mission_id} "
                "(it expired, was already resumed, or the service restarted). Ask the question again."
            )
        state.notices.append(
            f"Resumed investigation {investigation_id}: the final answer was written from the evidence "
            "retrieved before the interruption. No tool was run again."
        )
        log.info("analyst investigation resumed", extra={**state.context, "tools": state.tool_calls})
        return self._conclude(state)

    # ------------------------------------------------------------------ steps
    def _investigate(self, state: InvestigationState) -> None:
        nudged = False
        while state.rounds < self._max_rounds:
            state.rounds += 1
            reply = self._chat(
                state,
                state.messages,
                self._tools.specs(),
                max_tokens=TOOL_ROUND_TOKENS,
                stage=f"round {state.rounds}",
            )
            message = reply.message
            if not message.tool_calls:
                if state.tool_calls == 0 and not nudged:
                    nudged = True
                    if message.content:
                        state.messages.append(ChatMessage(role="assistant", content=message.content))
                    state.messages.append(ChatMessage(role="user", content=NUDGE))
                    continue
                state.stop_reason = "ready"
                break
            state.messages.append(message)
            for call in message.tool_calls:
                if state.tool_calls >= self._max_calls:
                    state.budget_note = (
                        f"The tool budget ({self._max_calls} executions per question) was reached; "
                        "further tool calls were not executed."
                    )
                    state.messages.append(
                        ChatMessage(
                            role="tool",
                            tool_name=call.name,
                            tool_call_id=call.call_id,
                            content=json.dumps({"ok": False, "error": state.budget_note}),
                        )
                    )
                    continue
                state.tool_calls += 1
                result = self._tools.execute(call.name, call.arguments, mission_id=state.mission_id)
                self._record(state, result, round_no=state.rounds, requested_by="model")
                state.messages.append(
                    ChatMessage(
                        role="tool", tool_name=call.name, tool_call_id=call.call_id, content=result.content()
                    )
                )
            if state.budget_note:
                state.stop_reason = "tool_budget"
                break
        else:  # every round was used and the model never said it was ready: say so, never hide it
            state.stop_reason = "round_limit"
            state.round_limit_note = ROUND_LIMIT_NOTE.format(rounds=self._max_rounds)
            log.warning(
                "analyst investigation reached the round limit",
                extra={**state.context, "rounds": state.rounds, "tools": state.tool_calls},
            )

    def _conclude(self, state: InvestigationState) -> tuple[AgentResponse, Conversation]:
        """Final answer, validation, and the response. Keeps the state when no answer was written."""
        try:
            draft, finalized_by = self._final_answer(state)
        except LLMTemporarilyUnavailableError as exc:
            raise self._interrupted(state, exc, stage="final answer") from exc
        status: InvestigationStatus = "COMPLETE" if draft is not None else "NO_VALID_ANSWER"
        response = self._validated(state, draft, status=status)
        if draft is None and self._pending is not None:
            self._pending.save(state.investigation_id, state.mission_id, state)
            response = response.model_copy(update={"resumable": True})
        if finalized_by is not None:  # say which model wrote the text, not only which investigated
            response = response.model_copy(
                update={"model": f"{response.model} (investigation) + {finalized_by} (final answer)"}
            )
        log.info(
            "analyst answered",
            extra={
                **state.context,
                "status": response.status,
                "provider": response.final_answer_provider,
                "model": response.model,
                "rounds": state.rounds,
                "stop_reason": state.stop_reason,
                "tools": state.tool_calls,
                "tool_failures": sum(1 for t in state.trace if not t.ok),
                "evidence": len(response.retrieved_evidence),
                "findings": len(response.findings),
                "removed_citations": len(response.removed_citations),
                "confidence": response.confidence,
                "provider_notices": len(response.notices),
                "duration_ms": response.duration_ms,
            },
        )
        return response, state.conversation.with_turn(response)

    def _interrupted(
        self, state: InvestigationState, exc: LLMTemporarilyUnavailableError, *, stage: str
    ) -> InvestigationInterruptedError:
        """The error for an investigation no model could continue: it carries the work so far."""
        state.interruption = (
            f"The {stage} was interrupted because no language model was available. Only the evidence "
            f"retrieved before the interruption ({state.tool_calls} tool call(s)) is shown; no "
            "interpretation was written."
        )
        partial = self._validated(state, None, status="INTERRUPTED")
        resumable = self._pending is not None
        if resumable:
            assert self._pending is not None
            self._pending.save(state.investigation_id, state.mission_id, state)
            partial = partial.model_copy(update={"resumable": True})
        log.warning(
            "analyst investigation interrupted",
            extra={
                **state.context,
                "stage": stage,
                "resumable": resumable,
                "rounds": state.rounds,
                "stop_reason": state.stop_reason,
                "tools": state.tool_calls,
                "evidence": len(partial.retrieved_evidence),
                "retry_after_seconds": exc.retry_after,
                "duration_ms": partial.duration_ms,
            },
        )
        kept = (
            f" The investigation so far ({state.tool_calls} tool call(s), "
            f"{len(partial.retrieved_evidence)} stored record(s)) was kept"
            + (
                f" as {state.investigation_id}: resume it to write the answer without re-running any tool."
                if resumable
                else "."
            )
        )
        return InvestigationInterruptedError(
            f"{exc}{kept}",
            investigation_id=state.investigation_id,
            resumable=resumable,
            partial=partial.model_dump(mode="json"),
            retry_after=exc.retry_after,
            rate_limited=exc.rate_limited,
        )

    def _record(
        self, state: InvestigationState, result: ToolResult, *, round_no: int, requested_by: str
    ) -> None:
        state.results.append(result)
        state.trace.append(
            ToolExecution(
                round=round_no,
                tool=result.name,
                arguments=result.arguments,
                ok=result.ok,
                error=result.error,
                evidence_count=len(result.evidence_ids),
                duration_ms=result.duration_ms,
                requested_by="agent" if requested_by == "agent" else "model",
            )
        )
        log.info(
            "analyst tool executed",
            extra={
                **state.context,
                "round": round_no,
                "tool": result.name,
                "ok": result.ok,
                "duration_ms": result.duration_ms,
                "evidence_count": len(result.evidence_ids),
                "argument_names": ",".join(sorted(result.arguments)),  # names only: values may be free text
            },
        )

    def _verified_prior(
        self, conversation: Conversation, mission_id: str
    ) -> tuple[set[str], dict[str, EvidenceSnippet]]:
        """IDs cited in earlier turns, re-checked against the database (never trusted blindly)."""
        cited = _dedupe([i for t in conversation.turns for i in t.evidence_ids])[-MAX_PRIOR_IDS:]
        verified = {i for i in cited if self._tools.exists(i, mission_id)}
        snippets: dict[str, EvidenceSnippet] = {}
        for evidence_id in verified:
            result = self._tools.execute(
                "get_correlated_evidence", {"evidence_id": evidence_id}, mission_id=mission_id
            )
            snippets.update(result.snippets)
        return verified, snippets

    @staticmethod
    def _opening(
        mission_id: str, question: str, conversation: Conversation, context: ToolResult
    ) -> list[ChatMessage]:
        messages = [ChatMessage(role="system", content=SYSTEM_MESSAGE)]
        for turn in conversation.turns:
            messages.append(ChatMessage(role="user", content=turn.question))
            messages.append(
                ChatMessage(
                    role="assistant",
                    content=json.dumps(
                        {"summary": turn.summary, "findings": turn.findings}, ensure_ascii=False
                    ),
                )
            )
        messages.append(
            ChatMessage(
                role="user",
                content=(
                    f"Mission under investigation: {mission_id}.\n"
                    f"Mission context, already retrieved with get_mission_summary:\n{context.content()}\n\n"
                    f"Question: {question}"
                ),
            )
        )
        return messages

    def _chat(
        self,
        state: InvestigationState,
        messages: list[ChatMessage],
        *args: Any,
        stage: str,
        model: ChatModel | None = None,
        **kwargs: Any,
    ) -> ChatReply:
        """One model request, attributed to the provider that answered. A provider notice on the
        reply (e.g. an automatic fallback) is kept for the answer and logged."""
        chat_model = model or self._model
        started = time.perf_counter()
        reply = chat_model.chat(messages, *args, **kwargs)
        state.model_calls.append(
            ModelCall(
                stage=stage,
                provider=reply.provider,
                model=reply.model or chat_model.name,
                duration_ms=int((time.perf_counter() - started) * 1000),
            )
        )
        if reply.notice:
            state.notices.append(reply.notice)
            log.warning(
                "analyst llm provider switched",
                extra={**state.context, "stage": stage, "provider": reply.provider},
            )
        return reply

    def _final_answer(self, state: InvestigationState) -> tuple[AnswerDraft | None, str | None]:
        """Ask for the structured answer: (draft or None, the finalizer's name if it wrote it).

        The provider enforces the JSON schema. The request repeats the investigation messages and
        tools exactly, without a new user message: the chat template puts the tool list before the
        LAST user message, so an added message would invalidate the cached prompt and re-read the
        whole investigation. (Cloud adapters drop the tools from a structured request themselves.)
        ``_recover_final_answer`` takes over (it never runs a tool) when:

        - the provider cannot generate the structured output at all (``LLMStructuredOutputError``);
        - every one of the ``FINAL_ANSWER_ATTEMPTS`` replies is not a valid answer (D2);
        - the reply cannot be used at all (``LLMResponseError``, D3).

        A permanent ``LLMUnavailableError`` (rejected key, missing model, nothing configured) is a
        configuration problem: as in the provider router, no other model is used to work around
        it. The answer is "no valid answer" and the investigation is kept for ``resume`` (D3).
        ``LLMTemporarilyUnavailableError`` (no provider left for now) propagates: the caller keeps
        the investigation as INTERRUPTED, to be resumed later.
        """
        request = list(state.messages)
        schema = AnswerDraft.model_json_schema()
        rejected = ""
        for attempt in range(FINAL_ANSWER_ATTEMPTS):
            try:
                reply = self._chat(
                    state, request, self._tools.specs(), response_format=schema, stage="final answer"
                )
            except LLMTemporarilyUnavailableError:
                raise  # transient: interrupted and kept, never reported as a failed answer
            except LLMStructuredOutputError as exc:
                reason = f"error code {exc.code}" if exc.code else "structured output failed"
                return self._recover_final_answer(state, schema, reason, error_code=exc.code)
            except LLMUnavailableError as exc:  # permanent: never worked around with another model
                return self._not_usable(state, exc)
            except LLMResponseError as exc:
                return self._recover_final_answer(
                    state, schema, "unusable reply", error_type=type(exc).__name__
                )
            try:
                return AnswerDraft.model_validate(json.loads(reply.message.content)), None
            except (json.JSONDecodeError, ValidationError) as exc:
                log.warning(
                    "analyst answer rejected",
                    extra={
                        **state.context,
                        "attempt": attempt + 1,
                        "error_type": type(exc).__name__,
                        "done_reason": reply.done_reason,
                    },
                )
                problem = (
                    "it was cut off; be shorter"
                    if reply.done_reason == "length"
                    else f"it was not valid: {str(exc)[:300]}"
                )
                rejected = type(exc).__name__
                request = [
                    *request,
                    ChatMessage(role="assistant", content=reply.message.content[:2000]),
                    ChatMessage(
                        role="user",
                        content=f"Your answer could not be used ({problem}). "
                        f"{FINAL_INSTRUCTION} Return only the JSON object.",
                    ),
                ]
        # D2: every reply was rejected. Recovery runs from the evidence transcript itself, without
        # the rejected replies, and reports the outcome; it never turns a bad reply into an answer.
        return self._recover_final_answer(state, schema, "invalid answer", error_type=rejected)

    def _recover_final_answer(
        self,
        state: InvestigationState,
        schema: dict[str, Any],
        reason: str,
        *,
        error_code: str | None = None,
        error_type: str | None = None,
    ) -> tuple[AnswerDraft | None, str | None]:
        """The investigating model could not write the structured answer. ``reason`` is a fixed
        phrase (never provider text): an error code, "structured output failed", "invalid answer"
        or "unusable reply". The investigation is complete: its messages, tool results and
        evidence IDs are kept as they are, and no tool is offered or run again.

        1. one retry on the same model, with a simpler instruction appended (same schema);
        2. then, if one is configured, the finalizer writes the answer from the same messages;
        3. otherwise (or if that fails too) no answer: the caller reports it, never inventing one.

        Bounded: at most one request per step, no loop. If the simpler retry finds the model
        permanently unusable (``LLMUnavailableError``: a configuration problem), the finalizer is
        NOT used to work around it (``_not_usable``). If a step failed only because a provider is
        temporarily unavailable and no answer was written, that ``LLMTemporarilyUnavailableError``
        is raised so the caller keeps the investigation as INTERRUPTED (transient, retry later)
        rather than reporting a failed answer.

        Every answer still goes through the agent's citation and timestamp validation.
        """
        primary = self._model.name
        transient: LLMTemporarilyUnavailableError | None = None

        def attempt(model: ChatModel, stage: str) -> tuple[AnswerDraft | None, str]:
            nonlocal transient
            try:
                return self._finalize_once(state, model, request, schema, stage)
            except LLMTemporarilyUnavailableError as exc:
                transient = exc
                return None, "temporarily unavailable"

        log.warning(
            "analyst final answer could not be generated; recovering from the same evidence",
            extra={
                **state.context,
                "model": primary,
                "reason": reason,
                "error_code": error_code,
                "error_type": error_type,
            },
        )
        request = [*state.messages, ChatMessage(role="user", content=SIMPLE_FINAL_INSTRUCTION)]
        try:
            draft, problem = attempt(self._model, "final answer (simpler retry)")
        except LLMUnavailableError as exc:  # permanent: no other model is used to work around it
            return self._not_usable(state, exc, f"{primary}: {reason}; simpler retry: model unavailable")
        if draft is not None:
            state.notices.append(
                f"{primary} could not generate the structured answer ({reason}); a simpler retry "
                "from the same evidence succeeded."
            )
            return draft, None
        problems = [f"{primary}: {reason}; simpler retry: {problem}"]
        finalizer = self._finalizer
        if finalizer is not None and finalizer.name != primary:
            log.warning(
                "analyst final answer: handing finalization to the fallback model",
                extra={**state.context, "model": primary, "finalizer": finalizer.name},
            )
            try:
                draft, problem = attempt(finalizer, "final answer (finalizer)")
            except LLMUnavailableError as exc:  # the finalizer's own configuration problem
                draft, problem = None, str(exc)[:200]
            if draft is not None:
                state.notices.append(
                    f"{primary} could not generate the structured answer ({reason}), also on a simpler "
                    f"retry; {finalizer.name} wrote the final answer from the same retrieved evidence. "
                    "No tool was run again."
                )
                return draft, finalizer.name
            problems.append(f"{finalizer.name}: {problem}")
        if transient is not None:
            log.warning(
                "analyst final answer: no model is available for now; keeping the investigation",
                extra={**state.context, "model": primary},
            )
            raise transient
        state.notices.append(
            "No language model produced a valid final answer (" + "; ".join(problems) + "). "
            "Nothing was invented: the retrieved evidence is listed in the tool trace."
        )
        log.warning("analyst final answer failed on every model", extra={**state.context, "model": primary})
        return None, None

    def _not_usable(
        self, state: InvestigationState, exc: LLMUnavailableError, problem: str | None = None
    ) -> tuple[None, None]:
        """The investigating model is permanently unusable for the final answer (rejected key,
        missing model, nothing configured). The provider router never switches providers for
        these errors, because another provider would only hide a configuration problem; the
        finalizer is not used to work around them either. No answer is written: the caller keeps
        the investigation (resumable once the configuration is fixed). The provider's message
        is not copied into the notice; only the error type is logged."""
        primary = self._model.name
        log.warning(
            "analyst final answer: the model is not usable; no other model is used for a configuration error",
            extra={**state.context, "model": primary, "error_type": type(exc).__name__},
        )
        state.notices.append(
            "No language model produced a valid final answer ("
            + (problem or f"{primary}: model unavailable")
            + "). This is a configuration problem (for example a rejected key or a missing model), so "
            "no other model was used. Nothing was invented: the retrieved evidence is listed in the "
            "tool trace."
        )
        return None, None

    def _finalize_once(
        self,
        state: InvestigationState,
        model: ChatModel,
        request: list[ChatMessage],
        schema: dict[str, Any],
        stage: str,
    ) -> tuple[AnswerDraft | None, str]:
        """One structured-answer request WITHOUT tools: (draft, "") or (None, a short reason).
        ``LLMUnavailableError`` (temporary or permanent) propagates: it is not a failed answer,
        and the caller decides what may happen next."""
        try:
            reply = self._chat(state, request, (), response_format=schema, stage=stage, model=model)
        except LLMStructuredOutputError as exc:
            return None, f"error code {exc.code}" if exc.code else "structured output failed"
        except LLMResponseError as exc:
            return None, str(exc)[:200]
        try:
            return AnswerDraft.model_validate(json.loads(reply.message.content)), ""
        except (json.JSONDecodeError, ValidationError) as exc:
            return None, f"the reply was not a valid answer ({type(exc).__name__})"

    # ------------------------------------------------------------------ validation
    def _snippets(self, state: InvestigationState) -> dict[str, EvidenceSnippet]:
        snippets: dict[str, EvidenceSnippet] = {**state.prior_snippets}
        for r in state.results:
            if r.ok:
                snippets.update(r.snippets)
        return snippets

    def _reference(
        self, evidence_id: str, snippets: dict[str, EvidenceSnippet], mission_id: str
    ) -> EvidenceRef:
        """The stored facts behind a verified ID. An ID no tool described (e.g. a rule-hit ID listed
        in an incident row) is described from its stored record, never by the model."""
        snippet = snippets.get(evidence_id)
        if snippet is None or snippet.kind not in _EVIDENCE_KINDS:
            described = self._tools.describe(evidence_id, mission_id)
            if described is not None:
                snippet = snippets[evidence_id] = described
        if snippet is None:
            return EvidenceRef(
                evidence_id=evidence_id,
                kind="RECORD",
                occurred_at=None,
                summary="A stored record returned by a tool; its details could not be read back.",
            )
        return EvidenceRef(
            evidence_id=evidence_id,
            kind=snippet.kind,
            occurred_at=snippet.occurred_at,
            summary=snippet.summary,
            origin=origin_of(snippet.kind),
            details=dict(snippet.details),
        )

    @staticmethod
    def _severity(claimed: Severity, refs: list[EvidenceRef]) -> tuple[Severity, SeverityBasis, list[str]]:
        """A finding's severity from the stored levels it cites (facts beat the model's opinion)."""

        def top(kind: str) -> Severity | None:
            names = [str(r.details.get("level")) for r in refs if r.kind == kind and r.details.get("level")]
            levels = [_SEVERITIES[n] for n in names if n in _SEVERITIES]
            if not levels:
                return None
            best: Severity = max(levels, key=lambda lv: _LEVEL_RANK[lv])
            return best

        incidents = [r.evidence_id for r in refs if r.kind == "INCIDENT"]
        incidents += [str(r.details["incident_id"]) for r in refs if r.details.get("incident_id")]
        if (level := top("INCIDENT")) is not None:
            return level, "INCIDENT_LEVEL", _dedupe(incidents)
        if (level := top("RULE_HIT")) is not None:
            return level, "RULE_HIT_LEVEL", _dedupe(incidents)
        observed = any(r.kind in ("FRAME", "DETECTION", "NOTIFICATION", "INCIDENT", "RULE_HIT") for r in refs)
        cap = _MODEL_SEVERITY_CAP["observation" if observed else "telemetry"]
        severity = claimed if _LEVEL_RANK[claimed] <= _LEVEL_RANK[cap] else cap
        return severity, "MODEL_ASSESSMENT", _dedupe(incidents)

    def _validated(
        self, state: InvestigationState, draft: AnswerDraft | None, *, status: InvestigationStatus
    ) -> AgentResponse:
        mission_id = state.mission_id
        results = state.results
        ok = [r for r in results if r.ok]
        allowed = {i for r in ok for i in r.evidence_ids} | state.prior_ids
        snippets = self._snippets(state)
        times = {t for r in ok for raw in r.timestamps if (t := _normalise_time(raw))}
        times |= {t for s in snippets.values() if (t := _normalise_time(s.occurred_at))}
        notes: list[str] = []
        stored_limits = _dedupe([lim for r in ok for lim in r.limitations])
        investigated = state.tool_calls > 0
        if not investigated:
            notes.append(
                "The model did not request any evidence tool for this question; only the mission "
                "summary retrieved by AEGIS was available to it."
            )
        extra_notes = [n for n in (state.budget_note, state.round_limit_note, state.interruption) if n]
        simulated = self._simulated(results)
        scope: RecommendationsScope = "NONE"
        retrieved = self._retrieved(state, snippets)
        common: dict[str, Any] = {
            "mission_id": mission_id,
            "question": state.question,
            "tools_used": _dedupe([t.tool for t in state.trace]),
            "tool_trace": state.trace,
            "model": self._model.name,
            "rounds": state.rounds,
            "investigation_id": state.investigation_id,
            "conversation_id": state.conversation.conversation_id,
            "simulated": simulated,
            "retrieved_evidence": retrieved,
            "model_calls": list(state.model_calls),
            "notices": _dedupe(state.notices),
            "final_answer_provider": None
            if draft is None
            else next(
                (
                    c.provider or c.model
                    for c in reversed(state.model_calls)
                    if c.stage.startswith("final answer")
                ),
                None,
            ),
            "duration_ms": int((time.monotonic() - state.started) * 1000),
        }

        if draft is None:
            answer = (
                "The investigation was interrupted before a language model could write an answer, so no "
                "interpretation is shown. The evidence retrieved so far is listed in the tool trace and "
                "retrieved_evidence."
                if status == "INTERRUPTED"
                else "The language model did not return a valid structured answer, so no interpretation is "
                "shown. The evidence it retrieved is listed in the tool trace."
            )
            return AgentResponse(
                **common,
                answer=answer,
                summary="No valid answer from the model.",
                findings=[],
                incidents=self._incidents(results, set(), model_only=True),
                evidence_ids=[],
                recommendations=[],
                limitations=[*notes, *extra_notes, *stored_limits],
                confidence=0.0,
                status=status,
                confidence_basis=["No interpretation was written, so there is nothing to be confident in."],
            )

        removed: list[str] = []
        findings: list[Finding] = []
        cited_total = cited_valid = 0
        for f in draft.findings:
            ids = _dedupe([i.strip() for i in f.evidence_ids])
            valid = [i for i in ids if i in allowed]
            cited_total += len(ids)
            cited_valid += len(valid)
            removed += [i for i in ids if i not in allowed]
            if not valid:
                notes.append(f"Removed the finding “{f.title}”: it cited no evidence that was retrieved.")
                continue
            when = _normalise_time(f.occurred_at)
            if f.occurred_at and when not in times:
                notes.append(
                    f"The time given for “{f.title}” ({f.occurred_at}) does not match any "
                    "retrieved record and was removed."
                )
                when = None
            refs = [self._reference(i, snippets, mission_id) for i in valid]
            if when is None:  # take the time from the cited evidence
                when = next((t for r in refs if (t := _normalise_time(r.occurred_at))), None)
            severity, basis, incident_ids = self._severity(f.severity, refs)
            if severity != f.severity:
                why = (
                    "the level of the stored incident it cites"
                    if basis == "INCIDENT_LEVEL"
                    else "the level of the stored rule hit it cites"
                    if basis == "RULE_HIT_LEVEL"
                    else "the highest severity its evidence can support without a rule finding"
                )
                notes.append(
                    f"The severity of “{f.title}” was set to {severity} ({why}); the model said {f.severity}."
                )
            findings.append(
                Finding(
                    title=f.title,
                    explanation=self._scrub(f.explanation, allowed, removed),
                    severity=severity,
                    occurred_at=when,
                    evidence_ids=valid,
                    evidence=refs,
                    severity_basis=basis,
                    model_severity=f.severity if severity != f.severity else None,
                    incident_ids=incident_ids,
                )
            )
        answer = self._scrub(draft.answer, allowed, removed)
        summary = self._scrub(draft.summary, allowed, removed)
        removed = _dedupe(removed)
        if removed:
            notes.append(
                f"{len(removed)} cited ID(s) were not in the retrieved evidence and were removed: "
                f"{', '.join(removed[:10])}."
            )
        cited = _dedupe([i for f in findings for i in f.evidence_ids])
        confidence, basis_notes = self._calibrated(
            state, draft, findings, cited_total, cited_valid, simulated=simulated
        )
        if draft.recommendations:
            scope = "SIMULATED_EXERCISE" if simulated else "FOR_HUMAN_REVIEW"
        if scope == "SIMULATED_EXERCISE":
            notes.append(
                "The recommendations concern a SIMULATED exercise: they are not operational instructions."
            )
        model_limits = [f"Model note: {lim}" for lim in draft.limitations]
        return AgentResponse(
            **common,
            answer=answer,
            summary=summary,
            findings=findings,
            incidents=self._incidents(results, set(cited), model_only=not cited),
            evidence_ids=cited,
            recommendations=draft.recommendations,
            limitations=_dedupe([*notes, *extra_notes, *stored_limits, *model_limits]),
            confidence=confidence,
            removed_citations=removed,
            status=status,
            recommendations_scope=scope,
            model_confidence=draft.confidence,
            confidence_label=_label(confidence),
            confidence_basis=basis_notes,
        )

    def _calibrated(
        self,
        state: InvestigationState,
        draft: AnswerDraft,
        findings: list[Finding],
        cited_total: int,
        cited_valid: int,
        *,
        simulated: bool | None,
    ) -> tuple[float, list[str]]:
        """The model's confidence, scaled and capped by what the stored evidence can support."""
        confidence = draft.confidence
        basis = [f"The model stated {draft.confidence:.2f}."]
        if cited_total and cited_valid < cited_total:
            confidence *= cited_valid / cited_total
            basis.append(
                f"Scaled by the share of its citations that were retrieved ({cited_valid}/{cited_total})."
            )
        caps: list[tuple[float, str]] = []
        if not cited_total or not findings:
            caps.append((CAP_NO_FINDINGS, "No finding is backed by retrieved evidence."))
        if simulated:
            caps.append(
                (
                    CAP_SIMULATED,
                    "The mission is simulated and its perception is text-based (no computer vision): "
                    "conclusions about real-world events cannot be stronger than that.",
                )
            )
        if findings and all(all(r.kind in ("TELEMETRY", "MISSION") for r in f.evidence) for f in findings):
            caps.append(
                (
                    CAP_TELEMETRY_ONLY,
                    "The findings rest only on telemetry or mission metadata, which cannot "
                    "show what was observed.",
                )
            )
        failed = {t.tool for t in state.trace if not t.ok} - {t.tool for t in state.trace if t.ok}
        if state.budget_note or state.round_limit_note or state.interruption or failed:
            caps.append(
                (
                    CAP_INCOMPLETE,
                    "The investigation was incomplete (tool budget or round limit reached, interrupted, "
                    "or a tool call failed and was not recovered).",
                )
            )
        if state.tool_calls == 0:
            caps.append((CAP_NOT_INVESTIGATED, "The model requested no evidence tool."))
        if draft.limitations:
            ceiling = max(CAP_LIMITATION_FLOOR, 0.9 - CAP_LIMITATION_STEP * len(draft.limitations))
            caps.append((ceiling, f"The model itself listed {len(draft.limitations)} limitation(s)."))
        for cap, why in caps:
            if confidence > cap:
                confidence = cap
                basis.append(f"Capped at {cap:.2f}: {why}")
        return round(max(0.0, min(1.0, confidence)), 2), basis

    @staticmethod
    def _simulated(results: list[ToolResult]) -> bool | None:
        """The mission's stored ``simulated`` flag, from the context the agent retrieved itself."""
        for r in results:
            mission = r.data.get("mission") if r.ok else None
            if isinstance(mission, dict) and "simulated" in mission:
                provenance = r.data.get("provenance") or {}
                return bool(mission["simulated"]) or bool(provenance.get("simulated_perception"))
        return None

    @staticmethod
    def _retrieved(state: InvestigationState, snippets: dict[str, EvidenceSnippet]) -> list[EvidenceRef]:
        """Every stored record the tools described, in retrieval order (bounded)."""
        refs = [
            EvidenceRef(
                evidence_id=s.evidence_id,
                kind=s.kind,
                occurred_at=s.occurred_at,
                summary=s.summary,
                origin=origin_of(s.kind),
                details=dict(s.details),
            )
            for s in snippets.values()
            if s.kind in _EVIDENCE_KINDS
        ]
        return refs[-MAX_RETRIEVED_EVIDENCE:]

    def _scrub(self, text: str, allowed: set[str], removed: list[str]) -> str:
        """Replace ID-like tokens in model text that are not in the retrieved evidence."""

        def check(match: re.Match[str]) -> str:
            token = match.group(0)
            if token in allowed:
                return token
            removed.append(token)
            return "[unverified ID removed]"

        return _ID_IN_TEXT.sub(check, text)

    @staticmethod
    def _incidents(results: list[ToolResult], cited: set[str], *, model_only: bool) -> list[dict[str, Any]]:
        """Stored incident records retrieved during the investigation (facts, not model output).

        With citations: the incidents cited, or whose rule hits are cited. Without: the incidents
        the model's own tool calls retrieved (not the agent's context summary).
        """
        found: dict[str, dict[str, Any]] = {}
        for r in results:
            if not r.ok or (model_only and r.name == "get_mission_summary"):
                continue
            rows = list(r.data.get("incidents") or [])
            if isinstance(r.data.get("incident"), dict):
                rows.append(
                    {
                        **r.data["incident"],
                        "evidence_hit_ids": [h["hit_id"] for h in r.data.get("rule_hits") or []],
                    }
                )
            for row in rows:
                incident_id = row.get("incident_id")
                related = incident_id in cited or bool(cited & set(row.get("evidence_hit_ids") or []))
                if incident_id and (model_only or related):
                    found.setdefault(
                        incident_id,
                        {
                            k: row[k]
                            for k in (
                                "incident_id",
                                "level",
                                "title",
                                "location",
                                "opened_at",
                                "last_seen",
                                "auto_status",
                                "closed_at",
                                "evidence_hit_ids",
                            )
                            if k in row
                        },
                    )
        return list(found.values())[:10]


def answer_error(exc: Exception) -> str:
    """An operator-safe message for a failed investigation."""
    if isinstance(exc, LLMResponseError):
        return f"The language model returned an unusable reply: {exc}"
    return str(exc)
