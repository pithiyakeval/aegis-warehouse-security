"""Deterministic, closed-world checks on one proposed finding and its own resolved references."""

from __future__ import annotations

import hashlib
import re
from datetime import datetime

from aegis.application.analyst.schemas import Claim, EvidenceRef, FindingDraft, Verification

_LOCATION = re.compile(r"\b(?:gate|zone|dock|aisle|bay|sector|warehouse)\s+[A-Z0-9](?:-?\d+)?\b", re.I)
_INCIDENT = re.compile(r"\b[\w.-]+-I\d{3,9}\b")
_TIMESTAMP = re.compile(r"\b\d{4}-\d\d-\d\d[T ]\d\d:\d\d(?::\d\d)?\b")
_OBSERVATION = re.compile(r"(?:an? |the )?([\w -]+?) was (?:described|seen|observed) at ([\w -]+)\.?", re.I)


def site_time(value: str | None) -> str | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.strip())
    except ValueError:
        return None
    # Stored observation times have no offset. Never infer an offset conversion.
    return None if parsed.tzinfo else parsed.isoformat()


def _literal_match(f: FindingDraft, ref: EvidenceRef) -> bool:
    """Exact stored wording or a narrowly constrained positive observation."""
    title = f.title.strip().casefold()
    body = f.explanation.strip().casefold()
    stored = str(ref.details.get("title") or "").casefold()
    description = str(ref.details.get("description") or "").casefold()
    reason = str(ref.details.get("reason") or "").casefold()
    if not body or not title:
        return False
    if title == stored and body == reason:
        return True
    if title == description and body == description:
        return True
    observation = _OBSERVATION.fullmatch(body)
    if not observation or title != stored.split(", ")[0]:
        return False
    subject, location = observation.groups()
    if location != str(ref.details.get("location")).casefold():
        return False
    # Require a complete stored positive subject, not a substring of a negated statement.
    return bool(
        re.match(
            r"^(?:an? )?(?:unidentified |unknown )?"
            + re.escape(subject)
            + r" (?:was )?seen at "
            + re.escape(location)
            + r"\b",
            reason,
        )
    )


def verify(
    mission: str, index: int, f: FindingDraft, refs: list[EvidenceRef]
) -> tuple[Claim, list[EvidenceRef]]:
    """References have already passed retrieval and mission membership checks in the agent."""
    statement = f"{f.title}: {f.explanation}"
    identity = "\0".join(
        (mission, str(index), statement, f.occurred_at or "", f.severity, *sorted(f.evidence_ids))
    )
    claim_id = hashlib.sha256(identity.encode()).hexdigest()[:24]
    locations = {s.casefold() for s in _LOCATION.findall(statement)}
    # Also recognize actual stored names outside standard Gate/Zone notation.
    for ref in refs:
        place = str(ref.details.get("location") or "").strip().casefold()
        if place and re.search(r"(?<!\w)" + re.escape(place) + r"(?!\w)", statement.casefold()):
            locations.add(place)
    named = set(_INCIDENT.findall(statement))
    # Only explicit source relationships qualify. An incident ID in prose is not a join.
    direct = {r.evidence_id for r in refs if r.kind == "INCIDENT" and _literal_match(f, r)}
    targets = named or direct
    times = set(_TIMESTAMP.findall(statement))
    if f.occurred_at:
        times.add(f.occurred_at)
    expected = {site_time(t) for t in times}
    reasons: list[str] = []
    conflicting: list[str] = []
    conflict_fields: list[str] = []
    related: list[EvidenceRef] = []
    support: list[str] = []
    matches: list[EvidenceRef] = []
    incidents: list[str] = []
    for ref in refs:
        eid = ref.evidence_id
        incident = eid if ref.kind == "INCIDENT" else ref.details.get("incident_id")
        if incident:
            incidents.append(incident)
        location = str(ref.details.get("location") or "").casefold()
        if locations and location and location not in locations:
            conflicting.append(eid)
            conflict_fields.append("location")
            reasons.append("Cited location differs from the claim.")
            continue
        if targets and incident and incident not in targets:
            conflicting.append(eid)
            conflict_fields.append("incident_id")
            reasons.append("Cited evidence belongs to a different incident.")
            continue
        related.append(ref)
        fact = _literal_match(f, ref)
        if fact:
            matches.append(ref)
        if fact or location in locations or incident in named:
            support.append(eid)
    if named and not named.issubset(incidents):
        reasons.append("Named incident is not linked to the cited records.")
    if len(locations) > 1:
        reasons.append("Multiple locations require separate checks.")
    # Never borrow a timestamp from another citation when a literal source is known.
    timed = [r for r in (matches or related) if r.occurred_at]
    observed = {site_time(r.occurred_at) for r in timed} - {None}
    if times and (None in expected or not expected.issubset(observed)):
        reasons.append("Claimed time is not established by the cited records.")
        if observed and None not in expected:
            conflict_fields.append("occurred_at")
            conflicting.extend(r.evidence_id for r in timed)
    levels = [r for r in related if r.kind == "INCIDENT" and r.details.get("level")]
    if not levels:
        levels = [r for r in related if r.kind == "RULE_HIT" and r.details.get("level")]
    for r in levels:
        if r.details["level"] != f.severity:
            conflict_fields.append("severity")
            reasons.append("Proposed severity conflicts with a stored level.")
            conflicting.append(r.evidence_id)
    if not levels and f.severity in ("HIGH", "CRITICAL"):
        reasons.append("No incident or rule establishes the proposed severity.")
    if len(refs) < len(set(f.evidence_ids)):
        reasons.append("Some references failed retrieval or scope validation.")
    status: Verification
    if conflicting:
        status = "CONTRADICTED"
    elif matches and not reasons:
        status = "SUPPORTED"
        reasons.append("Statement matches the stored description or incident observation.")
    elif support:
        status = "PARTIALLY_SUPPORTED"
        reasons.append("Only specific fields match. The full assertion is unverified.")
    else:
        status = "INCONCLUSIVE"
        reasons.append("No deterministic match for the assertion.")
    return Claim(
        claim_id=claim_id,
        mission_id=mission,
        statement=statement,
        claimed_time=f.occurred_at,
        claimed_severity=f.severity,
        sources=refs,
        incident_ids=list(dict.fromkeys(incidents)),
        conflict_fields=list(dict.fromkeys(conflict_fields)),
        supporting_ids=support,
        contradicting_ids=list(dict.fromkeys(conflicting)),
        status=status,
        explanation=" ".join(dict.fromkeys(reasons)),
    ), related
