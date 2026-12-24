"""Opt-in shadow evaluation over an authorized Analyst retrieval, never a new search."""

from collections.abc import Set

from aegis.application.analyst.schemas import EvidenceRef, FindingDraft, origin_of
from aegis.application.analyst.tools import AnalystTools
from aegis.core.analyst_diagnostics import event
from aegis.core.investigation_budget import Budget, Exhausted

from .engine import evaluate
from .records import VERSION, Result, Source


def assess_retrieved(
    mission: str, draft: FindingDraft, retrieved: Set[str], tools: AnalystTools, budget: Budget
) -> Result:
    """retrieved must come from successful scoped tools, never directly from model input."""
    sources: list[Source] = []
    try:
        for eid in dict.fromkeys(draft.evidence_ids):
            if eid not in retrieved or not eid.startswith(mission + "-F"):
                continue
            budget.check(verification=True)
            record = tools.describe(eid, mission)
            if record is None or record.evidence_id != eid or record.kind != "FRAME":
                continue
            ref = EvidenceRef(
                evidence_id=eid,
                kind=record.kind,
                occurred_at=record.occurred_at,
                summary=record.summary,
                origin=origin_of(record.kind),
                details=dict(record.details),
            )
            sources.append(Source(source_mission=mission, eligible=True, record=ref))
    except Exhausted:
        sources.clear()
    except Exception as exc:
        event("shadow_lookup_failed", version=VERSION, error_type=type(exc).__name__)
        sources.clear()
    return evaluate(mission, draft, sources, budget)
