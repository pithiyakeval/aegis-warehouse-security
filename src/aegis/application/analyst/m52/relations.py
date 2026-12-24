"""Bind explicit record predicates to eligible frames before evaluating polarity."""

import re

from aegis.application.analyst.m51.language import normalize
from aegis.application.analyst.m51.records import Frame, Part, local_time

REF = r"[\w.-]+-F\d{6,12}"
SUBJECT = rf"(?:frame |record |observation )?({REF})"
VERB = r"(?:recorded|observed|captured|logged|taken|made)"
FIELD = r"(?:location|place|site|time|timestamp)"
OUTER = re.compile(r"^(?:it is (?:not true|false) that|it isn't true that) ", re.I)
ORDER = re.compile(
    rf"{SUBJECT} (?:(?:was|is|did|occurred|came) )?(not )?("
    r"before|after|earlier than|later than|preceded?|follow(?:ed)?|prior to|"
    rf"at the same location as|simultaneous with) {SUBJECT}",
    re.I,
)
PAIR = re.compile(
    rf"(?:{SUBJECT} and {SUBJECT}|(?:the two|both) (?:frames|records|observations)) "
    rf"(?:were|are) (not )?(?:{VERB} )?(?:in |at )?(?:the )?(same|different) "
    r"(?:locations?|places?|sites?)",
    re.I,
)
VALUE = re.compile(
    rf"(?:the )?(?:recorded |capture )?({FIELD}) (?:of|for) {SUBJECT} (?:is|was) (not )?(.+)", re.I
)
DIRECT = re.compile(
    rf"{SUBJECT} (?:(?:is|was) )?(not )?(?:(?:{VERB}|took place|occurred) )?(not )?(?:at|in) (.+)", re.I
)
FRONT = re.compile(rf"(.+?) (?:is|was) where {SUBJECT} was {VERB}", re.I)
BOTH = re.compile(rf"(?:both|the two) (?:frames|observations|records) were (not )?(?:{VERB} )?at (.+)", re.I)
LABEL = re.compile(r"(gate|zone|sector|dock|bay|aisle|warehouse) [a-z0-9-]+", re.I)


def unknown(text: str) -> Part:
    return Part(
        statement=text, relation="unresolved", reason="Missing operand or ambiguous field, scope or polarity."
    )


def outcome(text: str, relation: str, frames: list[Frame], holds: bool, negative: bool, detail: str) -> Part:
    ids = tuple(dict.fromkeys(f.id for f in frames))
    truth = holds != negative
    return Part(
        statement=text,
        relation=relation,
        negated=negative,
        subject=ids[0],
        supporting=ids if truth else (),
        contradicting=() if truth else ids,
        reason=detail,
    )


def field(text: str, f: Frame, value: str, kind: str, negative: bool) -> Part:
    if kind in ("timestamp", "time") or (kind == "auto" and re.match(r"^\d{4}-", value)):
        try:
            when = local_time(value)
        except ValueError:
            return unknown(text)
        if f.time is None:
            return unknown(text)
        return outcome(
            text, "timestamp", [f], f.time == when, negative, f"Stored site time {f.time.isoformat()}."
        )
    actual, claimed = normalize(f.place), normalize(value)
    if actual != claimed:
        a, b = LABEL.fullmatch(actual), LABEL.fullmatch(claimed)
        if not a or not b or a[1] != b[1]:
            return unknown(text)
    return outcome(text, "location", [f], actual == claimed, negative, f"Stored place label {f.place}.")


def relation(text: str, frames: list[Frame]) -> list[Part] | None:
    raw = " ".join(text.split())
    outer = bool(OUTER.match(raw))
    raw = OUTER.sub("", raw, count=1)
    lookup = {f.id: f for f in frames}
    if m := ORDER.fullmatch(raw):
        a, b = lookup.get(m[1]), lookup.get(m[4])
        if not a or not b:
            return [unknown(text)]
        op = m[3].lower()
        neg = outer ^ bool(m[2])
        if op == "at the same location as":
            return [
                outcome(
                    text,
                    "same place",
                    [a, b],
                    normalize(a.place) == normalize(b.place),
                    neg,
                    f"Place labels {a.place} and {b.place}.",
                )
            ]
        if a.time is None or b.time is None:
            return [unknown(text)]
        if op == "simultaneous with":
            holds = a.time == b.time
        elif op in ("before", "earlier than", "prior to", "precede", "preceded"):
            holds = a.time < b.time
        else:
            holds = a.time > b.time
        return [
            outcome(
                text, op, [a, b], holds, neg, f"Site times {a.time.isoformat()} and {b.time.isoformat()}."
            )
        ]
    if m := PAIR.fullmatch(raw):
        pair = [lookup[x] for x in (m[1], m[2]) if x in lookup] if m[1] else frames
        if len(pair) != 2 or pair[0].id == pair[1].id:
            return [unknown(text)]
        labels = [f.place for f in pair]
        return [
            outcome(
                text,
                "same place",
                pair,
                normalize(labels[0]) == normalize(labels[1]),
                outer ^ bool(m[3]) ^ (m[4].lower() == "different"),
                f"Stored labels {labels[0]} and {labels[1]}.",
            )
        ]
    if m := BOTH.fullmatch(raw):
        if len(frames) != 2 or outer:
            return [unknown(text)]
        return [field(text, f, m[2], "location", bool(m[1])) for f in frames]
    if m := VALUE.fullmatch(raw):
        key, value, kind, neg = m[2], m[4], m[1].lower(), bool(m[3])
    elif m := DIRECT.fullmatch(raw):
        if m[2] and m[3]:
            return [unknown(text)]
        key, value, kind, neg = m[1], m[4], "auto", bool(m[2] or m[3])
    elif m := FRONT.fullmatch(raw):
        key, value, kind, neg = m[2], m[1], "location", False
    else:
        return None
    return [field(text, lookup[key], value, kind, outer ^ neg) if key in lookup else unknown(text)]
