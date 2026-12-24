"""Bind the Analyst checkpoint codec to the journal's opaque job records."""
import json
from dataclasses import dataclass
from typing import Any

from aegis.application.analyst.agent import InvestigationState
from aegis.application.analyst.checkpoint import Checkpoint
from aegis.application.analyst.recovery import DEFAULT_CAPACITY
from aegis.application.analyst.schemas import AgentResponse, Conversation
from aegis.application.analyst.tools import TOOL_NAMES, evidence_ids_in
from aegis.infrastructure.database.sqlite.analyst_jobs import JobStore, Ticket
from aegis.infrastructure.database.sqlite.investigation_journal import Journal as SQLiteJournal

__all__ = ["Jobs", "Journal", "Ticket"]


def canonical(turns: Conversation) -> str:
    return json.dumps(turns.model_dump(mode="json"), sort_keys=True, allow_nan=False)


@dataclass(frozen=True)
class Claim:
    token: str
    state: InvestigationState


class Journal(SQLiteJournal):
    """Typed boundary. Decode inside storage transactions so invalid data rolls back."""

    def trusted(self, owner: str, mission: str, supplied: Conversation) -> Conversation | None:
        if mission != supplied.mission_id:
            return None
        return self.read_turns(owner, mission, supplied.conversation_id, canonical(supplied),
                               Conversation.model_validate_json)

    def save(self, owner: str, answer: AgentResponse, turns: Conversation, *,
             pending: InvestigationState | None = None, token: str | None = None,
             follow_up: bool = False, job_token: str | None = None) -> bool:
        """Insert once, or replace only our claimed pending row. Return actual resumability."""
        mid, iid, cid = answer.mission_id, answer.investigation_id, turns.conversation_id
        if turns.mission_id != mid or answer.conversation_id != cid:
            raise ValueError("Mixed conversation")
        snap = Checkpoint.capture(pending, self.clock()) if pending else None
        if snap and (snap.mission_id != mid or snap.investigation_id != iid
                     or snap.conversation.conversation_id != cid or snap.conversation.mission_id != mid):
            raise ValueError("Mixed checkpoint")
        return self.save_record(
            owner, mid, iid, cid, answer.question, answer.status, canonical(turns),
            lambda recover: answer.model_copy(update={"resumable": recover}).model_dump_json(),
            snap.model_dump_json() if snap else None,
            snap.started_at + snap.limits.elapsed if snap else None,
            token, follow_up, job_token, DEFAULT_CAPACITY,
        )

    def claim(self, owner: str, mission: str, iid: str) -> Claim:
        def decode(payload: str, cid: str, now: float) -> InvestigationState:
            state = Checkpoint.model_validate_json(payload).restore(now)
            if (state.mission_id != mission or state.investigation_id != iid
                    or state.conversation.conversation_id != cid
                    or state.conversation.mission_id != mission):
                raise ValueError("Invalid checkpoint")
            return state

        token, state = self.claim_record(owner, mission, iid, decode)
        return Claim(token, state)

    def get(self, owner: str, mission: str, iid: str) -> tuple[AgentResponse, Conversation]:
        def decode(raw_answer: str, raw_turns: str, cid: str,
                   live: bool) -> tuple[AgentResponse, Conversation]:
            answer = AgentResponse.model_validate_json(raw_answer)
            turns = Conversation.model_validate_json(raw_turns)
            if (answer.mission_id != mission or turns.mission_id != mission or answer.investigation_id != iid
                    or answer.conversation_id != cid or turns.conversation_id != cid):
                raise ValueError("Mixed record")
            return answer.model_copy(update={"resumable": live}), turns

        return self.read_record(owner, mission, iid, decode)


class Jobs(JobStore):
    db: Journal

    def __init__(self, journal: Journal) -> None:
        super().__init__(journal)

    def describe(self, owner: str, mission: str, iid: str) -> dict[str, Any]:
        def preview(payload: str, cid: str) -> dict[str, Any]:
            snap = Checkpoint.model_validate_json(payload)
            if (snap.mission_id != mission or snap.investigation_id != iid
                    or snap.conversation.mission_id != mission or snap.conversation.conversation_id != cid):
                raise ValueError("Mixed checkpoint")
            ids = evidence_ids_in(snap.results)
            snippets = {key: item for result in snap.results if result.ok
                        for key, item in result.snippets.items() if key == item.evidence_id and key in ids}
            return {
                **({"retry_at": snap.retry_at} if snap.retry_at else {}),
                "question": snap.question, "models": snap.used["models"], "evidence": len(ids),
                "tools": [{"name": t.tool if t.tool in TOOL_NAMES else "unknown",
                           "ok": t.ok, "count": t.evidence_count} for t in snap.trace],
                "preview": [{"id": item.evidence_id, "summary": item.summary[:180]}
                            for item in list(snippets.values())[:3]],
            }

        return self.status(owner, mission, iid, preview=preview)

    def submit(self, owner: str, state: InvestigationState, key: str, follow: bool) -> str:
        snap = Checkpoint.capture(state, self.db.clock())
        return self.enqueue(owner, state.mission_id, state.investigation_id,
                            state.conversation.conversation_id, key, state.question,
                            canonical(state.conversation) if follow else "",
                            snap.model_dump_json(), snap.started_at + snap.limits.elapsed)
