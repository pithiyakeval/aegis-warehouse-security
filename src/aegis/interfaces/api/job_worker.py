"""Opt-in single-slot worker. Run with python -m aegis.interfaces.api.job_worker."""
from __future__ import annotations

import logging
import os
import time
from copy import copy
from dataclasses import replace

from aegis.application.analyst.agent import InvestigationAgent, InvestigationState
from aegis.application.analyst.checkpoint import Checkpoint
from aegis.bootstrap.container import build_analyst, build_video_intelligence
from aegis.bootstrap.history import Jobs, Journal, Ticket
from aegis.core.config import Settings
from aegis.core.exceptions import (
    ConcurrentUpdateError,
    DatabaseUnavailableError,
    LLMTemporarilyUnavailableError,
)
from aegis.core.investigation_budget import Budget
from aegis.core.logging import configure_logging
from aegis.interfaces.api.identity import Directory

log = logging.getLogger(__name__)


class JobBudget(Budget):
    """Persist admissions before dispatch and reconcile usage on return."""

    def __init__(self, jobs: Jobs, ticket: Ticket, state: InvestigationState) -> None:
        previous = state.budget
        super().__init__(previous.limits)
        self.start, self.used = previous.start, previous.used
        self.unknown, self.stops = previous.unknown, previous.stops
        self.jobs, self.ticket, self.state = jobs, ticket, state

    def persist(self) -> None:
        # A crash inside a provider call leaves a charged invocation with unknown usage.
        ledger = copy(self)
        if self.active:
            ledger.active = False
            ledger.unknown = {k: v + 1 for k, v in self.unknown.items()}
        state = replace(self.state, budget=ledger, rounds=self.used["rounds"])
        snap = Checkpoint.capture(state, self.jobs.db.clock())
        self.jobs.update(self.ticket, snap.model_dump_json())

    def tool(self, kind: str) -> None:
        if kind == "summary" and self.used["summary"]:
            # Re-read bootstrap context under its original single logical reservation.
            self.check()
        else:
            super().tool(kind)
        self.persist()

    def model(self, *, final: bool, retry: bool = False) -> int:
        available = super().model(final=final, retry=retry)
        self.persist()
        return available

    def transport(self, final: bool, wait: float = 0) -> None:
        super().transport(final, wait)
        self.persist()

    def finish(self, input_tokens: int | None, output_tokens: int | None) -> None:
        super().finish(input_tokens, output_tokens)
        self.persist()


def restore(jobs: Jobs, ticket: Ticket) -> InvestigationState:
    state = Checkpoint.model_validate_json(ticket.checkpoint).restore(jobs.db.clock())
    if (state.investigation_id != ticket.iid or state.mission_id != ticket.mission
            or state.conversation.mission_id != ticket.mission
            or state.conversation.conversation_id != ticket.cid):
        raise ValueError("Mixed checkpoint")
    if not state.messages and state.budget.used["summary"]:
        # Bootstrap was interrupted. Only the read-only context can be reconstructed.
        state.results.clear()
        state.trace.clear()
    if state.messages and state.budget.used["tools"] > state.tool_calls:
        # No committed result for this admission. Never redispatch the uncertain call.
        for i in reversed(range(len(state.messages))):
            msg = state.messages[i]
            if msg.tool_calls:
                done = len(state.messages) - i - 1
                if done:
                    state.messages[i] = msg.model_copy(update={"tool_calls": msg.tool_calls[:done]})
                else:
                    state.messages.pop(i)
                break
        state.budget_note = "Discovery interrupted during a tool call. Evidence may be incomplete."
    state.budget = JobBudget(jobs, ticket, state)
    return state


def run_one(jobs: Jobs, directory: Directory, analyst: InvestigationAgent) -> bool:
    ticket = jobs.claim()
    if ticket is None:
        return False
    started = time.monotonic()
    log.info("job claimed", extra={"investigation_id": ticket.iid, "attempt": ticket.attempts,
                                   "lease_recovery": ticket.reclaimed, "age_ms": ticket.wait_ms})
    try:
        try:
            if not directory.may_execute(ticket.owner, ticket.mission):
                jobs.update(ticket)
                return True
            state = restore(jobs, ticket)
            answer, turns = analyst.execute_state(state)
            if answer.status == "COMPLETE":
                jobs.db.save(ticket.owner, answer, turns, job_token=ticket.token)
            else:
                jobs.update(ticket)
        except LLMTemporarilyUnavailableError as exc:
            delay = 0.0
            if analyst.profile == "compact-v1":
                delay = max(exc.retry_after or 0, 61 if exc.rate_limited else 10)
            jobs.update(ticket, retry=True, delay=delay)
        except (ConcurrentUpdateError, DatabaseUnavailableError):
            raise
        except Exception as exc:
            log.error("Job failed", extra={"error_type": type(exc).__name__, "job_id": ticket.iid})
            jobs.update(ticket)
    except ConcurrentUpdateError:
        # A cancelled, expired, deleted or superseded worker cannot publish.
        log.info("Job claim lost", extra={"job_id": ticket.iid})
    finally:
        log.info("worker attempt ended", extra={"investigation_id": ticket.iid,
                                               "duration_ms": int((time.monotonic() - started) * 1000)})
    return True


def main() -> None:
    settings = Settings.from_env()
    configure_logging(settings.log_level)
    directory = Directory(os.environ["AEGIS_IDENTITIES"])
    journal = Journal.configured(settings)
    if journal.readiness() != "durable" or not settings.is_persistent:
        raise SystemExit("Worker requires durable history and persistent mission storage.")
    jobs = Jobs(journal)
    store = build_video_intelligence(settings, worker=True)
    try:
        analyst = build_analyst(store)
        while True:
            try:
                if not run_one(jobs, directory, analyst):
                    time.sleep(2)
            except DatabaseUnavailableError:
                log.error("Journal unavailable. Retrying.")
                time.sleep(5)
    finally:
        store.close()


if __name__ == "__main__":
    main()
