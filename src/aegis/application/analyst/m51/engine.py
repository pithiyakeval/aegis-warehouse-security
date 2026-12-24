"""M5.1 offline frame verification, separate from operational generation."""

import time

from aegis.application.analyst.schemas import FindingDraft, Verification
from aegis.core.analyst_diagnostics import event
from aegis.core.investigation_budget import Budget, Exhausted

from .language import components, normalize
from .records import VERSION, C, P, Part, Result, S, Source, U, gate, local_time


def decide(parts: list[Part], rejected: list[str]) -> tuple[Verification, str]:
    if any(p.supporting and p.disputed for p in parts):
        return U, "Opposing records require reconciliation."
    if any(p.disputed for p in parts):
        return C, "A material predicate conflicts directly with a scoped record."
    if not any(p.supporting for p in parts):
        return U, "No established material predicate."
    if rejected or any(not p.supporting for p in parts):
        return P, "Only some predicates or citations are established."
    return S, "Every material predicate is covered."


def evaluate(
    mission: str,
    draft: FindingDraft,
    sources: list[Source],
    budget: Budget,
) -> Result:
    start = time.perf_counter()
    rejected: list[str] = []
    text = draft.explanation
    parts: list[Part] = []
    try:
        budget.check(verification=True)
        frames, rejected = gate(mission, draft.evidence_ids, sources, budget)
        if draft.occurred_at:
            when = local_time(draft.occurred_at)
            rejected.extend(f.id for f in frames if f.time != when)
            frames = [f for f in frames if f.time == when]
        allowed = {f.id for f in frames}
        if not frames or not text.strip():
            parts = [
                Part(
                    statement=text, relation="eligibility", reason="No eligible timed source or empty claim."
                )
            ]
        else:
            parts = components(text, frames)
            if not parts:
                raise ValueError("Untraceable assessment")
            if normalize(draft.title) not in ("record comparison", "site observation", normalize(text)):
                parts.extend(components(draft.title, frames))
            if draft.severity not in ("LOW", "INFO"):
                parts.append(
                    Part(statement=draft.severity, relation="level", reason="Frame has no incident severity.")
                )
        if any(not set(p.supporting + p.contradicting) <= allowed for p in parts):
            raise ValueError("Untraceable assessment")
        budget.check(verification=True)
        status, reason = decide(parts, rejected)
        used = {eid for part in parts for eid in part.supporting}
        if status == S and allowed - used:
            status, reason = P, "Some supplied citations do not substantiate a predicate."
    except Exception as exc:
        event("frame_assessment_failed", version=VERSION, error_type=type(exc).__name__)
        reason = (
            "Budget exhausted." if isinstance(exc, Exhausted) else "Invalid input or assessment unavailable."
        )
        status = U
        parts = [Part(statement=text, relation="unavailable", reason=reason)]
    return Result(
        title=draft.title,
        statement=text,
        mission=mission,
        decision=status,
        components=tuple(parts),
        rejected=tuple(rejected),
        unsupported=tuple(p.statement for p in parts if not p.supporting),
        rationale=reason,
        review=status != S,
        duration_ms=(time.perf_counter() - start) * 1000,
    )
