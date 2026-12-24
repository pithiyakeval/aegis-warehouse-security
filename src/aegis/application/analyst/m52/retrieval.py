"""Read authorized citations first. Then search both polarities in one bounded event window."""

from collections.abc import Set

from aegis.application.analyst.m51.records import Source, gate
from aegis.application.analyst.schemas import EvidenceRef, FindingDraft, origin_of
from aegis.application.analyst.tools import MAX_SEARCH_RESULTS, AnalystTools, EvidenceSnippet
from aegis.core.analyst_diagnostics import event
from aegis.core.investigation_budget import Budget

from .engine import Assessment, evaluate


def _source(mission: str, s: EvidenceSnippet) -> Source:
    return Source(
        source_mission=mission,
        eligible=True,
        record=EvidenceRef(
            evidence_id=s.evidence_id,
            kind=s.kind,
            occurred_at=s.occurred_at,
            summary=s.summary,
            origin=origin_of(s.kind),
            details=dict(s.details),
        ),
    )


def assess_retrieved(
    mission: str, draft: FindingDraft, retrieved: Set[str], tools: AnalystTools, budget: Budget
) -> Assessment:
    """retrieved is the caller's trusted set of successful scoped retrievals."""
    sources: list[Source] = []
    neighbors: list[Source] = []
    incomplete = False
    try:
        for eid in dict.fromkeys(draft.evidence_ids):
            if eid not in retrieved or not eid.startswith(mission + "-F"):
                continue
            budget.check(verification=True)
            s = tools.describe(eid, mission)
            if s and s.evidence_id == eid and s.kind == "FRAME":
                sources.append(_source(mission, s))
        frames, bad = gate(mission, draft.evidence_ids, sources, budget)
        anchors = {(f.time, f.place) for f in frames}
        if not bad and len(anchors) == 1 and frames[0].time is not None:
            anchor = frames[0]
            stamp = frames[0].time.isoformat()
            budget.tool("tools")
            # Do not filter on the claim's words. A contrary state can use disjoint wording.
            result = tools.execute(
                "search_frames",
                dict(location=anchor.place, start_time=stamp, end_time=stamp, limit=MAX_SEARCH_RESULTS),
                mission_id=mission,
            )
            incomplete = not result.ok or result.data.get("total_matches", 0) > MAX_SEARCH_RESULTS
            if result.ok:
                visible = set(result.evidence_ids)
                rows = [
                    s
                    for key, s in result.snippets.items()
                    if s.kind == "FRAME" and s.evidence_id == key and key in visible
                ]
                incomplete = (
                    incomplete
                    or len(rows) != result.data.get("total_matches")
                    or not all(f.id in {r.evidence_id for r in rows} for f in frames)
                )
                neighbors = [_source(mission, r) for r in rows if r.evidence_id not in draft.evidence_ids]
    except Exception as exc:
        incomplete = True
        event("m52_context_unavailable", error_type=type(exc).__name__)
    return evaluate(mission, draft, sources, budget, neighbors=tuple(neighbors), incomplete=incomplete)
