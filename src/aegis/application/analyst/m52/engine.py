"""Evidence-bound M5.2 shadow assessment. No model or operational registration."""

import re
from typing import Literal

from aegis.application.analyst.m51.engine import decide
from aegis.application.analyst.m51.language import CAUSAL, RISK, SPLIT, components, normalize
from aegis.application.analyst.m51.records import Frame, Part, Source, Strict, gate, local_time
from aegis.application.analyst.schemas import FindingDraft, Verification
from aegis.core.analyst_diagnostics import event
from aegis.core.investigation_budget import Budget, Exhausted

from .relations import OUTER, PAIR, REF, relation, unknown


class Assessment(Strict):
    version: Literal["m5.2.0"] = "m5.2.0"
    mission: str
    title: str
    statement: str
    decision: Verification
    components: tuple[Part, ...]
    cited: tuple[str, ...]
    additional: tuple[str, ...]
    rejected: tuple[str, ...]
    context: tuple[Frame, ...]
    rationale: str
    review: bool


# Preserve every modifier. A change of object, direction or attribute prevents a match.
ACTION = re.compile(
    r"(?:(a|an|the|no) )?([a-z -]{1,70}?) (?:(?:was|is|did) )?(not )?"
    r"(entering|entered|enter|leaving|left|leave|standing|stood|walking|walked|moving|moved|rising|rose) (.+)"
)
VERBS = {
    "entered": "entering",
    "enter": "entering",
    "left": "leaving",
    "leave": "leaving",
    "stood": "standing",
    "walked": "walking",
    "moved": "moving",
    "rose": "rising",
}


def action(text: str) -> tuple[str, str, str, bool] | None:
    raw = normalize(text)
    m = ACTION.fullmatch(OUTER.sub("", raw, count=1))
    if re.search(r"\b(?:was|is) (?:entered|left|walked|moved)\b", raw):
        return None
    if not m or re.search(r"\b(no|not|never|maybe|possibly|same|was|did|is)\b", m[2]):
        return None
    if m[1] == "no" and m[3]:
        return None
    return m[2], VERBS.get(m[4], m[4]), m[5], bool(OUTER.match(raw)) ^ (m[1] == "no" or bool(m[3]))


def atomic(text: str, frames: list[Frame]) -> list[Part]:
    linked = relation(text, frames)
    if linked is not None:
        return linked
    if re.search(REF, text) or re.search(r"\b(?:possibly|perhaps|might|either|unless|or)\b", text, re.I):
        return [unknown(text)]
    target = action(text)
    if target and not RISK.search(text) and not CAUSAL.search(text):
        yes: list[str] = []
        no: list[str] = []
        for frame in frames:
            fact = action(frame.text)
            if fact and fact[:3] == target[:3]:
                (yes if fact[3] == target[3] else no).append(frame.id)
        if yes or no:
            if no and len({(f.time, f.place) for f in frames}) > 1:
                return [unknown(text)]
            return [
                Part(
                    statement=text,
                    relation=target[1],
                    subject=target[0],
                    attribute=target[2],
                    negated=target[3],
                    supporting=tuple(yes),
                    contradicting=tuple(no),
                    reason="Action, subject and object matched. Compared explicit polarity.",
                )
            ]
    return components(text, frames)


def analyze(text: str, frames: list[Frame], context: list[Frame], budget: Budget) -> list[Part]:
    raw = text.strip().rstrip(".")
    if PAIR.fullmatch(raw):
        return atomic(raw, frames)
    if re.search(r"\b(?:if|unless|either|possibly|maybe|or)\b", raw, re.I):
        return [unknown(text)]
    clauses = SPLIT.split(raw)
    if len(clauses) > 12 or not all(clauses) or (len(clauses) > 1 and OUTER.match(raw)):
        return [unknown(text)]
    parts = []
    for clause in clauses:
        budget.check(verification=True)
        if CAUSAL.search(clause) and re.search(REF, clause):
            for side in CAUSAL.split(clause)[::2]:
                parts.extend(atomic(side.strip(), frames))
            parts.append(Part(statement=clause, relation="cause", reason="No causal evidence."))
        else:
            scope = (
                frames if re.search(REF, clause) or re.search(r"\b(both|two)\b", clause, re.I) else context
            )
            parts.extend(atomic(clause, scope))
    return parts


def evaluate(
    mission: str,
    draft: FindingDraft,
    sources: list[Source],
    budget: Budget,
    *,
    neighbors: tuple[Source, ...] = (),
    incomplete: bool = False,
) -> Assessment:
    frames: list[Frame] = []
    extra: list[Frame] = []
    rejected: list[str] = []
    text = draft.explanation
    try:
        budget.check(verification=True)
        frames, rejected = gate(mission, draft.evidence_ids, sources, budget)
        if draft.occurred_at:
            when = local_time(draft.occurred_at)
            rejected.extend(f.id for f in frames if f.time != when)
            frames = [f for f in frames if f.time == when]
        anchors = {(f.time, f.place) for f in frames}
        if neighbors and len(anchors) == 1 and frames[0].time is not None:
            ids = [s.record.evidence_id for s in neighbors if s.record.evidence_id not in draft.evidence_ids]
            candidates, invalid = gate(mission, ids, list(neighbors), budget)
            extra = [f for f in candidates if (f.time, f.place) in anchors]
            incomplete = incomplete or bool(invalid)
        context = frames + extra
        available = {f.id for f in context}
        parts = analyze(text, frames, context, budget) if frames and text.strip() else [unknown(text)]
        if normalize(draft.title) not in ("record comparison", "site observation", normalize(text)):
            parts.extend(analyze(draft.title, frames, context, budget))
        if draft.severity not in ("LOW", "INFO"):
            parts.append(unknown(draft.severity))
        budget.check(verification=True)
        applied = {eid for p in parts for eid in p.supporting + p.contradicting}
        if not applied <= available or not parts:
            raise ValueError("Untraceable component")
        status, reason = decide(parts, rejected)
        if status == "SUPPORTED" and any(f.id not in applied for f in frames):
            status, reason = "PARTIALLY_SUPPORTED", "Some cited observations are unrelated."
        if incomplete:
            status, reason = "INCONCLUSIVE", "Event context incomplete. Review required."
    except Exception as exc:
        event("m52_verification_failed", error_type=type(exc).__name__)
        status = "INCONCLUSIVE"
        reason = "Deadline exhausted." if isinstance(exc, Exhausted) else "Assessment unavailable."
        parts = [unknown(text)]
    return Assessment(
        mission=mission,
        title=draft.title,
        statement=text,
        decision=status,
        components=tuple(parts),
        cited=tuple(draft.evidence_ids),
        additional=tuple(f.id for f in extra),
        rejected=tuple(rejected),
        context=tuple(frames + extra),
        rationale=reason,
        review=status != "SUPPORTED",
    )
