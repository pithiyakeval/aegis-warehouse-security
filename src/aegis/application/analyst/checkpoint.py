"""Versioned JSON for the agent's existing final-answer recovery boundary."""
from __future__ import annotations

import time
from dataclasses import replace
from typing import Literal

from pydantic import BaseModel, ConfigDict

from aegis.application.analyst.agent import InvestigationState
from aegis.application.analyst.schemas import Conversation, ModelCall, ToolExecution
from aegis.application.analyst.tools import EvidenceSnippet, ToolResult
from aegis.core.analyst_prompts.v1 import PROMPT_VERSION
from aegis.core.investigation_budget import Budget, Limits
from aegis.domain.llm import ChatMessage


class Checkpoint(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    version: Literal[1]
    retry_at: float | None = None
    profile: Literal["standard", "compact-v1"] = "standard"
    prompt_version: str
    investigation_id: str
    mission_id: str
    question: str
    conversation: Conversation
    messages: list[ChatMessage]
    results: list[ToolResult]
    trace: list[ToolExecution]
    prior_ids: set[str]
    prior_snippets: dict[str, EvidenceSnippet]
    notices: list[str]
    model_calls: list[ModelCall]
    rounds: int
    tool_calls: int
    budget_note: str | None
    round_limit_note: str | None
    stop_reason: str | None
    interruption: str | None
    interrupted_by: str | None
    limits: Limits
    used: dict[str, int]
    unknown: dict[str, int]
    stops: list[str]
    started_at: float

    @classmethod
    def capture(cls, state: InvestigationState, now: float) -> Checkpoint:
        budget = state.budget
        if budget.active:
            raise ValueError("Cannot save an in-flight invocation")
        # Finalization does not need private provider reasoning or signed tool metadata.
        messages = [m.model_copy(update={
            "reasoning": None,
            "tool_calls": tuple(c.model_copy(update={"signature": None}) for c in m.tool_calls),
        }) for m in state.messages]
        # The messages already hold the bounded model-visible tool payloads. Keep
        # only the additional fields used by _simulated, _incidents and verification.
        needed = {"mission", "provenance", "incidents", "incident", "rule_hits"}
        results = [
            replace(r, arguments={}, timestamps=(), error=None, duration_ms=0,
                    data={key: value for key, value in r.data.items() if key in needed})
            for r in state.results
        ]
        return cls.model_validate({
            **{k: v for k, v in vars(state).items() if k not in {"started", "budget"}},
            "messages": messages, "results": results, "version": 1,
            "prompt_version": state.context["prompt_version"],
            "limits": budget.limits, "used": budget.used, "unknown": budget.unknown,
            "stops": budget.stops, "started_at": now - (budget.clock() - budget.start),
        })

    def restore(self, now: float) -> InvestigationState:
        budget = Budget(self.limits)
        expected = PROMPT_VERSION if self.profile == "standard" else self.profile
        if (self.prompt_version != expected or now < self.started_at
                or self.used.keys() != budget.used.keys() or self.unknown.keys() != budget.unknown.keys()
                or any(n < 0 for n in (*self.used.values(), *self.unknown.values()))):
            raise ValueError("Incompatible checkpoint")
        budget.used.update(self.used)
        budget.unknown.update(self.unknown)
        budget.stops = self.stops
        budget.start = time.monotonic() - (now - self.started_at)
        return InvestigationState(
            investigation_id=self.investigation_id, mission_id=self.mission_id, question=self.question,
            conversation=self.conversation, messages=self.messages, results=self.results, trace=self.trace,
            prior_ids=self.prior_ids, prior_snippets=self.prior_snippets, notices=self.notices,
            model_calls=self.model_calls, rounds=self.rounds, tool_calls=self.tool_calls,
            budget_note=self.budget_note, round_limit_note=self.round_limit_note,
            stop_reason=self.stop_reason, interruption=self.interruption, interrupted_by=self.interrupted_by,
            started=budget.start, budget=budget, profile=self.profile,
        )
