"""The bounded investigation agent: question -> tool calls -> evidence -> validated answer.

A controlled tool-calling loop (no LangGraph; it is not installed and not needed):

1. the agent retrieves the mission context itself (``get_mission_summary``);
2. the model chooses tools (native function calling); every call is validated and executed
   by ``AnalystTools`` against the application services, and its result is sent back;
3. at most ``MAX_ROUNDS`` model rounds and ``MAX_TOOL_CALLS`` tool executions per question;
4. the model writes a structured answer (JSON schema enforced by the provider);
5. the agent validates it: cited IDs must appear in the retrieved evidence, timestamps must
   match retrieved timestamps, unsupported findings are removed, and every change is
   reported in ``limitations``.

Stored facts (incidents, evidence snippets, the tool trace) come from tool results; the
model's text is interpretation and is labelled as such.
"""

from __future__ import annotations

import json
import logging
import re
from datetime import datetime
from typing import Any

from pydantic import ValidationError

from aegis.application.analyst.llm import ChatModel
from aegis.application.analyst.schemas import (
    AgentResponse,
    AnswerDraft,
    Conversation,
    EvidenceRef,
    Finding,
    ToolExecution,
)
from aegis.application.analyst.tools import AnalystTools, EvidenceSnippet, ToolResult
from aegis.core.exceptions import (
    InvalidInputError,
    LLMResponseError,
    LLMStructuredOutputError,
    LLMUnavailableError,
    MissionNotFoundError,
)
from aegis.domain.llm import ChatMessage, ChatReply

log = logging.getLogger(__name__)

MAX_ROUNDS = 4
MAX_TOOL_CALLS = 8
MAX_QUESTION_CHARS = 1000
MAX_PRIOR_IDS = 60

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


class InvestigationAgent:
    def __init__(
        self,
        model: ChatModel,
        tools: AnalystTools,
        *,
        max_rounds: int = MAX_ROUNDS,
        max_tool_calls: int = MAX_TOOL_CALLS,
        finalizer: ChatModel | None = None,
    ) -> None:
        """``finalizer``: a second model that may write ONLY the final answer, from the same
        retrieved evidence, when ``model`` cannot generate the structured answer even on a
        simpler retry (``LLMStructuredOutputError``). It is never offered tools."""
        self._model = model
        self._tools = tools
        self._max_rounds = max_rounds
        self._max_calls = max_tool_calls
        self._finalizer = finalizer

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

        trace: list[ToolExecution] = []
        results: list[ToolResult] = []
        context = self._tools.execute("get_mission_summary", {}, mission_id=mission_id)
        if not context.ok:
            raise MissionNotFoundError(mission_id)
        self._record(trace, results, context, round_no=0, requested_by="agent")

        prior_ids, prior_snippets = self._verified_prior(conversation, mission_id)
        messages = self._opening(mission_id, question, conversation, context)
        rounds, model_calls, nudged = 0, 0, False
        notices: list[str] = []  # provider notes (e.g. an automatic fallback), shown with the answer
        budget_note: str | None = None
        while rounds < self._max_rounds:
            rounds += 1
            reply = self._chat(notices, messages, self._tools.specs(), max_tokens=TOOL_ROUND_TOKENS)
            message = reply.message
            if not message.tool_calls:
                if model_calls == 0 and not nudged:
                    nudged = True
                    if message.content:
                        messages.append(ChatMessage(role="assistant", content=message.content))
                    messages.append(ChatMessage(role="user", content=NUDGE))
                    continue
                break
            messages.append(message)
            for call in message.tool_calls:
                if model_calls >= self._max_calls:
                    budget_note = (
                        f"The tool budget ({self._max_calls} executions per question) was reached; "
                        "further tool calls were not executed."
                    )
                    messages.append(
                        ChatMessage(
                            role="tool",
                            tool_name=call.name,
                            tool_call_id=call.call_id,
                            content=json.dumps({"ok": False, "error": budget_note}),
                        )
                    )
                    continue
                model_calls += 1
                result = self._tools.execute(call.name, call.arguments, mission_id=mission_id)
                self._record(trace, results, result, round_no=rounds, requested_by="model")
                messages.append(
                    ChatMessage(
                        role="tool", tool_name=call.name, tool_call_id=call.call_id, content=result.content()
                    )
                )
            if budget_note:
                break

        draft, finalized_by = self._final_answer(messages, notices)
        response = self._validated(
            mission_id,
            question,
            draft,
            results,
            trace,
            rounds,
            prior_ids,
            prior_snippets,
            extra_notes=[budget_note] if budget_note else [],
            investigated=model_calls > 0,
        ).model_copy(update={"notices": _dedupe(notices)})
        if finalized_by is not None:  # say which model wrote the text, not only which investigated
            response = response.model_copy(
                update={"model": f"{response.model} (investigation) + {finalized_by} (final answer)"}
            )
        log.info(
            "analyst answered",
            extra={
                "mission_id": mission_id,
                "rounds": rounds,
                "tools": model_calls,
                "findings": len(response.findings),
                "removed_citations": len(response.removed_citations),
                "provider_notices": len(response.notices),
            },
        )
        return response, conversation.with_turn(response)

    # ------------------------------------------------------------------ steps
    @staticmethod
    def _record(
        trace: list[ToolExecution],
        results: list[ToolResult],
        result: ToolResult,
        *,
        round_no: int,
        requested_by: str,
    ) -> None:
        results.append(result)
        trace.append(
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

    def _chat(self, notices: list[str], messages: list[ChatMessage], *args: Any, **kwargs: Any) -> ChatReply:
        """One model request. A provider notice on the reply (e.g. a fallback) is kept for the answer."""
        reply = self._model.chat(messages, *args, **kwargs)
        if reply.notice:
            notices.append(reply.notice)
        return reply

    def _final_answer(
        self, messages: list[ChatMessage], notices: list[str]
    ) -> tuple[AnswerDraft | None, str | None]:
        """Ask for the structured answer: (draft or None, the finalizer's name if it wrote it).

        The provider enforces the JSON schema. The request repeats the investigation messages and
        tools exactly, without a new user message: the chat template puts the tool list before the
        LAST user message, so an added message would invalidate the cached prompt and re-read the
        whole investigation. (Cloud adapters drop the tools from a structured request themselves.)
        If the provider cannot generate the structured output at all, ``_recover_final_answer``
        takes over; it never runs a tool.
        """
        request = list(messages)
        schema = AnswerDraft.model_json_schema()
        for attempt in range(2):
            try:
                reply = self._chat(notices, request, self._tools.specs(), response_format=schema)
            except LLMStructuredOutputError as exc:
                return self._recover_final_answer(messages, notices, schema, exc)
            try:
                return AnswerDraft.model_validate(json.loads(reply.message.content)), None
            except (json.JSONDecodeError, ValidationError) as exc:
                log.warning(
                    "analyst answer rejected",
                    extra={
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
                request = [
                    *request,
                    ChatMessage(role="assistant", content=reply.message.content[:2000]),
                    ChatMessage(
                        role="user",
                        content=f"Your answer could not be used ({problem}). "
                        f"{FINAL_INSTRUCTION} Return only the JSON object.",
                    ),
                ]
        return None, None

    def _recover_final_answer(
        self,
        messages: list[ChatMessage],
        notices: list[str],
        schema: dict[str, Any],
        failure: LLMStructuredOutputError,
    ) -> tuple[AnswerDraft | None, str | None]:
        """The provider could not generate the structured answer (e.g. Groq's HTTP 400
        ``json_validate_failed``). The investigation is complete: its messages, tool results and
        evidence IDs are kept as they are, and no tool is offered or run again.

        1. one retry on the same model, with a simpler instruction appended (same schema);
        2. then, if one is configured, the finalizer writes the answer from the same messages;
        3. otherwise (or if that fails too) no answer: the caller reports it, never inventing one.

        Every answer still goes through the agent's citation and timestamp validation.
        """
        primary = self._model.name
        reason = f"error code {failure.code}" if failure.code else "structured output failed"
        log.warning(
            "analyst final answer could not be generated; retrying once with a simpler request",
            extra={"model": primary, "error_code": failure.code},
        )
        request = [*messages, ChatMessage(role="user", content=SIMPLE_FINAL_INSTRUCTION)]
        draft, problem = self._finalize_once(self._model, request, notices, schema)
        if draft is not None:
            notices.append(
                f"{primary} could not generate the structured answer ({reason}); a simpler retry "
                "from the same evidence succeeded."
            )
            return draft, None
        problems = [f"{primary}: {reason}; simpler retry: {problem}"]
        finalizer = self._finalizer
        if finalizer is not None and finalizer.name != primary:
            log.warning(
                "analyst final answer: handing finalization to the fallback model",
                extra={"model": primary, "finalizer": finalizer.name},
            )
            draft, problem = self._finalize_once(finalizer, request, notices, schema)
            if draft is not None:
                notices.append(
                    f"{primary} could not generate the structured answer ({reason}), also on a simpler "
                    f"retry; {finalizer.name} wrote the final answer from the same retrieved evidence. "
                    "No tool was run again."
                )
                return draft, finalizer.name
            problems.append(f"{finalizer.name}: {problem}")
        notices.append(
            "No language model produced a valid final answer (" + "; ".join(problems) + "). "
            "Nothing was invented: the retrieved evidence is listed in the tool trace."
        )
        log.warning("analyst final answer failed on every model", extra={"model": primary})
        return None, None

    @staticmethod
    def _finalize_once(
        model: ChatModel, request: list[ChatMessage], notices: list[str], schema: dict[str, Any]
    ) -> tuple[AnswerDraft | None, str]:
        """One structured-answer request WITHOUT tools: (draft, "") or (None, a short reason)."""
        try:
            reply = model.chat(request, (), response_format=schema)
        except LLMStructuredOutputError as exc:
            return None, f"error code {exc.code}" if exc.code else "structured output failed"
        except (LLMResponseError, LLMUnavailableError) as exc:
            return None, str(exc)[:200]
        if reply.notice:
            notices.append(reply.notice)
        try:
            return AnswerDraft.model_validate(json.loads(reply.message.content)), ""
        except (json.JSONDecodeError, ValidationError) as exc:
            return None, f"the reply was not a valid answer ({type(exc).__name__})"

    # ------------------------------------------------------------------ validation
    def _validated(
        self,
        mission_id: str,
        question: str,
        draft: AnswerDraft | None,
        results: list[ToolResult],
        trace: list[ToolExecution],
        rounds: int,
        prior_ids: set[str],
        prior_snippets: dict[str, EvidenceSnippet],
        extra_notes: list[str],
        investigated: bool,
    ) -> AgentResponse:
        ok = [r for r in results if r.ok]
        allowed = {i for r in ok for i in r.evidence_ids} | prior_ids
        snippets: dict[str, EvidenceSnippet] = {**prior_snippets}
        for r in ok:
            snippets.update(r.snippets)
        times = {t for r in ok for raw in r.timestamps if (t := _normalise_time(raw))}
        times |= {t for s in snippets.values() if (t := _normalise_time(s.occurred_at))}
        notes: list[str] = []
        stored_limits = _dedupe([lim for r in ok for lim in r.limitations])
        if not investigated:
            notes.append(
                "The model did not request any evidence tool for this question; only the mission "
                "summary retrieved by AEGIS was available to it."
            )

        if draft is None:
            return AgentResponse(
                mission_id=mission_id,
                question=question,
                answer="The language model did not return a valid structured answer, so no interpretation is "
                "shown. The evidence it retrieved is listed in the tool trace.",
                summary="No valid answer from the model.",
                findings=[],
                incidents=self._incidents(results, set(), model_only=True),
                evidence_ids=[],
                recommendations=[],
                tools_used=_dedupe([t.tool for t in trace]),
                tool_trace=trace,
                limitations=[*notes, *extra_notes, *stored_limits],
                confidence=0.0,
                model=self._model.name,
                rounds=rounds,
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
            if when is None:  # take the time from the cited evidence
                when = next(
                    (t for i in valid if (s := snippets.get(i)) and (t := _normalise_time(s.occurred_at))),
                    None,
                )
            refs = [
                EvidenceRef(
                    evidence_id=i,
                    kind=snippets[i].kind,
                    occurred_at=snippets[i].occurred_at,
                    summary=snippets[i].summary,
                )
                if i in snippets
                else EvidenceRef(
                    evidence_id=i, kind="RECORD", occurred_at=None, summary="Retrieved by a tool."
                )
                for i in valid
            ]
            findings.append(
                Finding(
                    title=f.title,
                    explanation=self._scrub(f.explanation, allowed, removed),
                    severity=f.severity,
                    occurred_at=when,
                    evidence_ids=valid,
                    evidence=refs,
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
        if cited_total:
            confidence = draft.confidence * cited_valid / cited_total
        else:
            confidence = min(draft.confidence, 0.5)
        model_limits = [f"Model note: {lim}" for lim in draft.limitations]
        return AgentResponse(
            mission_id=mission_id,
            question=question,
            answer=answer,
            summary=summary,
            findings=findings,
            incidents=self._incidents(results, set(cited), model_only=not cited),
            evidence_ids=cited,
            recommendations=draft.recommendations,
            tools_used=_dedupe([t.tool for t in trace]),
            tool_trace=trace,
            limitations=_dedupe([*notes, *extra_notes, *stored_limits, *model_limits]),
            confidence=round(max(0.0, min(1.0, confidence)), 2),
            model=self._model.name,
            rounds=rounds,
            removed_citations=removed,
        )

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
