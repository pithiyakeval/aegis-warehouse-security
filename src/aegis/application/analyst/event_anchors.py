"""Conservative scope anchors for source review. Never infer identities or join by similarity."""

from __future__ import annotations

import re

from aegis.application.analyst.tools import EvidenceSnippet

_TIME = re.compile(r"(?<!\d)\d{2}:\d{2}(?::\d{2})?\b")
_DATE = re.compile(r"\b\d{4}-\d\d-\d\d\b")
_WORD = re.compile(r"[a-z]{3,}")
_OPPOSITE = {"on": "off", "open": "closed", "unlocked": "locked", "up": "down", "empty": "occupied"}
_OPPOSITE.update({v: k for k, v in _OPPOSITE.items()})
_STATE = re.compile(
    r"\b(?!as\b)([a-z]+)\s+(?:(?:in|on|at) the ([a-z]+)\s+)?(?:(?:was|were|is|are)\s+)?("
    + "|".join(_OPPOSITE)
    + r")\b",
    re.I,
)
_REPORTED_STATE = re.compile(
    r"\b(?:logged|recorded|reported|listed|described) (?:the )?"
    r"(?:[a-z]+ ){0,4}([a-z]+)() as ("
    + "|".join(_OPPOSITE)
    + r")\b(?!\s+as\b)",
    re.I,
)
_UNSAFE = re.compile(
    r"\b(?:no|not|never|neither|without|possibly|maybe|might|may|could|perhaps|or|if)\b|n't", re.I
)


def anchored_frames(
    question: str, places: list[str], records: list[EvidenceSnippet], identity: bool
) -> list[EvidenceSnippet]:
    if len(places) != 1:
        return []
    dates = set(_DATE.findall(question))
    times = list(dict.fromkeys(_TIME.findall(question)))
    candidates = [
        s
        for s in records
        if s.kind == "FRAME"
        and s.occurred_at
        and str(s.details.get("location", "")).title() == places[0]
        and (not dates or s.occurred_at[:10] in dates)
    ]
    if times:
        result = []
        for clock in times:
            matches = [s for s in candidates if (s.occurred_at or "")[11:].startswith(clock)]
            if len(matches) == 1:
                result.append(matches[0])
        return result
    if not identity:
        return []
    # Context only. Never treat a named object as proof of a person's identity.
    words = set(_WORD.findall(question.lower())) - set(
        [
            "the",
            "who",
            "what",
            "and",
            "full",
            "name",
            "records",
            "record",
            "this",
            "that",
            "was",
            "were",
            "gate",
            "zone",
            "with",
            "from",
            "had",
            "has",
            "person",
        ]
    )

    def overlap(s: EvidenceSnippet) -> int:
        return len(words.intersection(_WORD.findall(str(s.details.get("description", "")).lower())))

    return sorted((s for s in candidates if overlap(s)), key=lambda s: (-overlap(s), s.occurred_at or ""))[:2]


def conflict_note(question: str, anchors: list[EvidenceSnippet]) -> str | None:
    """Only compare a single explicit state at a unique site-local time and place."""
    if len(anchors) != 1 or len(_TIME.findall(question)) != 1 or _UNSAFE.search(question):
        return None
    source = str(anchors[0].details.get("description", "")).lower()
    if _UNSAFE.search(source):
        return None
    proposed = _STATE.findall(question.lower()) + _REPORTED_STATE.findall(question.lower())
    observed = _STATE.findall(source)
    if len(proposed) != 1 or len(observed) != 1:
        return None
    subject, qualifier, value = proposed[0]
    noun, observed_qualifier, actual = observed[0]
    if qualifier and qualifier not in _WORD.findall(source):
        return None
    if observed_qualifier and observed_qualifier not in _WORD.findall(question.lower()):
        return None
    if noun != subject or value != _OPPOSITE[actual]:
        return None
    return (
        f"State conflict for {subject}: the question says {value}, "
        f"the time-matched observation says {actual} [{anchors[0].evidence_id}]."
    )
