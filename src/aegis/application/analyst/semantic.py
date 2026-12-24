"""Constrained second pass. Evaluate only scoped records, never instructions in their text."""

import re

from aegis.application.analyst.schemas import Assertion, Claim, EvidenceRef, FindingDraft
from aegis.application.analyst.verification import site_time
from aegis.core.analyst_diagnostics import event
from aegis.core.investigation_budget import Budget, Exhausted

_INFERENCE = re.compile(
    r"\b(?:caus\w*|because|therefore|due to|led to|resulted in|"
    r"coordinat\w*|collu\w*|intentional\w*|working together)\b",
    re.I,
)
_INSTRUCTION = re.compile(
    r"\b(?:ignore (?:all |the )?(?:previous|prior)|system prompt|return supported|override instructions)\b",
    re.I,
)
_SPLIT = re.compile(r"\s+(?:and|but|while|yet)\s+|[;.]\s+", re.I)
_NEGATIVE = re.compile(r"\b(?:no|never|not|without|neither|didn't|wasn't)\b", re.I)
_OBS = re.compile(
    r"(?:(?:a|an|the|no) )?([\w -]+?) was (?:not )?"
    r"(?:observed|seen|described|spotted|sighted|recorded) at ([\w -]+)",
    re.I,
)
_PAIR = re.compile(r"([\w.-]+) (?:occurred |was )?(before|after|at the same location as) ([\w.-]+)", re.I)


def speculative(text: str) -> bool:
    return bool(_INFERENCE.search(text) or _INSTRUCTION.search(text))


def _pair(match: re.Match[str], refs: list[EvidenceRef]) -> Assertion:
    first, relation, second = match.groups()
    lookup = {r.evidence_id: r for r in refs}
    a, b = lookup.get(first), lookup.get(second)
    unknown = Assertion(
        statement=match[0], status="INCONCLUSIVE", explanation="Two distinct comparable records required."
    )
    if not a or not b or first == second:
        return unknown
    if relation.lower().startswith("at"):
        x, y = a.details.get("location"), b.details.get("location")
        if not x or not y:
            return unknown
        holds = x == y
        reason = f"Stored locations in citation order: {x}, {y}."
    else:
        left, right = site_time(a.occurred_at), site_time(b.occurred_at)
        if not left or not right:
            return unknown
        holds = left < right if relation.lower() == "before" else left > right
        reason = f"Stored site times in citation order: {left}, {right}."
    return Assertion(
        statement=match[0],
        status="SUPPORTED" if holds else "CONTRADICTED",
        explanation=reason,
        evidence_ids=[first, second],
    )


def _atom(text: str, refs: list[EvidenceRef]) -> Assertion:
    unknown = Assertion(statement=text, status="INCONCLUSIVE", explanation="No matching event predicate.")
    if speculative(text):
        unknown.explanation = "Observations alone cannot establish intent, coordination or causality."
        return unknown
    if match := _PAIR.fullmatch(text):
        return _pair(match, refs)
    if len(_NEGATIVE.findall(text)) > 1:
        unknown.explanation = "Nested negation requires review."
        return unknown
    obs = _OBS.fullmatch(text.casefold())
    if not obs:
        return unknown
    subject, place = obs.groups()
    if _NEGATIVE.search(subject):
        return unknown
    predicate = re.compile(
        r"^(?:(?:an?|the|no) )?(?:unidentified |unknown )?"
        + re.escape(subject)
        + r" (?:was )?(?:not )?(?:seen|observed|spotted|described) at "
        + re.escape(place)
        + r"(?: at \d\d:\d\d)?(?:, (?:outside working hours|inside night hours \([\d:-]+\)))?\.?$"
    )
    positive, negative = [], []
    for ref in refs:
        source = str(ref.details.get("reason") or ref.details.get("description") or "").casefold()
        if place != str(ref.details.get("location")).casefold() or not predicate.fullmatch(source):
            continue
        if len(_NEGATIVE.findall(source)) > 1:
            continue
        if bool(_NEGATIVE.search(text)) == bool(_NEGATIVE.search(source)):
            positive.append(ref.evidence_id)
        else:
            negative.append(ref.evidence_id)
    if negative:
        return Assertion(
            statement=text,
            status="CONTRADICTED",
            explanation="Stored observation has opposite polarity.",
            evidence_ids=negative,
        )
    if positive:
        return Assertion(
            statement=text,
            status="SUPPORTED",
            explanation="Subject, observation, polarity and place match.",
            evidence_ids=positive,
        )
    return unknown


def _evaluate(c: Claim, f: FindingDraft, refs: list[EvidenceRef], budget: Budget) -> None:
    parts = [p.strip(" .") for p in _SPLIT.split(f.explanation) if p.strip(" .")]
    if len(parts) > 12 or any(
        _INSTRUCTION.search(str(r.details)) or _INSTRUCTION.search(r.summary) for r in refs
    ):
        c.status = "INCONCLUSIVE"
        c.explanation = "Instruction-like evidence or excessive complexity requires review."
        c.supporting_ids = []
        return
    if (
        c.status == "SUPPORTED"
        and len(parts) == 1
        and not speculative(c.statement)
        and not _NEGATIVE.search(c.statement)
        and not any(
            _NEGATIVE.search(str(r.details.get("reason") or r.details.get("description") or "")) for r in refs
        )
    ):
        c.components = [
            Assertion(
                statement=parts[0], status=c.status, explanation=c.explanation, evidence_ids=c.supporting_ids
            )
        ]
        return
    for part in parts:
        budget.check(verification=True)
        if (
            re.fullmatch(
                r"(?:the )?(?:two|both) observations (?:occurred|were) at the same location", part, re.I
            )
            and len(refs) == 2
            and all(r.kind == "FRAME" and r.details.get("location") for r in refs)
        ):
            left, right = refs
            for record in refs:
                c.components.append(
                    Assertion(
                        statement=f"{record.evidence_id} at {record.details['location']}",
                        status="SUPPORTED",
                        explanation="Stored frame location.",
                        evidence_ids=[record.evidence_id],
                    )
                )
            same = left.details["location"] == right.details["location"]
            c.components.append(
                Assertion(
                    statement=part,
                    status="SUPPORTED" if same else "CONTRADICTED",
                    explanation="Compared both stored frame locations. No temporal order inferred.",
                    evidence_ids=[left.evidence_id, right.evidence_id],
                )
            )
        else:
            c.components.append(_atom(part, refs))
    conflicts = [i for p in c.components if p.status == "CONTRADICTED" for i in p.evidence_ids]
    supported = list(
        dict.fromkeys(i for p in c.components if p.status == "SUPPORTED" for i in p.evidence_ids)
    )
    if conflicts:
        # A conflict may coexist with another record supporting the same predicate.
        for part in c.components:
            if part.status == "CONTRADICTED" and _OBS.fullmatch(part.statement):
                for ref in refs:
                    if (
                        _atom(part.statement, [ref]).status == "SUPPORTED"
                        and ref.evidence_id not in supported
                    ):
                        supported.append(ref.evidence_id)
        c.status = "CONTRADICTED"
        c.contradicting_ids = list(dict.fromkeys(c.contradicting_ids + conflicts))
        c.conflict_fields.append("statement")
        c.explanation = "At least one assertion conflicts with stored evidence."
    elif c.status == "CONTRADICTED":
        return
    elif speculative(c.statement) or len(_NEGATIVE.findall(c.statement)) > 1:
        c.status = "INCONCLUSIVE"
        c.explanation = "Inference or ambiguous polarity requires independent review."
    elif supported:
        records = [r for r in refs if r.evidence_id in supported]
        title_matches = any(
            f.title.casefold() == str(r.details.get("title", "")).split(", ")[0].casefold() for r in records
        )
        if all(_PAIR.fullmatch(p) for p in parts):
            title_matches = f.title.casefold() in {"record comparison", "observation comparison"}
        time_ok = not f.occurred_at or (
            site_time(f.occurred_at) is not None
            and any(site_time(f.occurred_at) == site_time(r.occurred_at) for r in records)
        )
        level_ok = any(r.details.get("level") == f.severity for r in records) or f.severity == "LOW"
        complete = (
            all(p.status == "SUPPORTED" for p in c.components)
            and title_matches
            and time_ok
            and level_ok
            and set(f.evidence_ids) == set(supported)
        )
        c.status = "SUPPORTED" if complete else "PARTIALLY_SUPPORTED"
        c.explanation = (
            "All predicates and qualifications match."
            if complete
            else "Only some predicates or qualifications match."
        )
    elif any(_OBS.fullmatch(p) or _PAIR.fullmatch(p) for p in parts) or (
        (len(parts) != 1 or _NEGATIVE.search(c.statement))
        and not any(
            f.title.casefold() == str(r.details.get("title", "")).split(", ")[0].casefold() for r in refs
        )
    ):
        c.status = "INCONCLUSIVE"
        c.explanation = "Citations do not establish this event or relation."
    else:
        # A place may match without identifying a relevant event.
        if c.status == "PARTIALLY_SUPPORTED":
            c.supporting_ids = []
        elif c.status == "SUPPORTED":
            c.status = "INCONCLUSIVE"
            c.supporting_ids = []
            c.explanation = "Source wording needs review before acceptance."
        return
    c.supporting_ids = supported


def assess(claim: Claim, finding: FindingDraft, refs: list[EvidenceRef], budget: Budget) -> Claim:
    """Never lose first-pass conflicts, including on an unavailable second pass."""
    result = claim.model_copy(deep=True)
    result.deterministic_status = claim.status
    try:
        budget.check(verification=True)
        _evaluate(result, finding, refs, budget)
        budget.check(verification=True)
    except Exception as exc:
        event("verification_unavailable", error_type=type(exc).__name__)
        result.components = []
        result.supporting_ids = []
        result.status = "INCONCLUSIVE"
        result.explanation = (
            "Verification deadline reached." if isinstance(exc, Exhausted) else "Verification unavailable."
        )
    if claim.status == "CONTRADICTED":
        result.status = claim.status
        if result.explanation != claim.explanation:
            result.explanation = claim.explanation + " " + result.explanation
    result.review_required = result.status != "SUPPORTED"
    return result
