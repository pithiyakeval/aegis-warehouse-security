"""Finite observation grammar. Only whole clauses can supply a predicate."""

import re
from dataclasses import dataclass

from .records import Frame, Part

PAIR = re.compile(
    r"([\w.-]+) (?:was |occurred )?(before|after|earlier than|later than|at the same location as) ([\w.-]+)",
    re.I,
)
CAUSAL = re.compile(r"\b(because|caused|led to|due to|resulted in)\b", re.I)
RISK = re.compile(
    r"\b(coordinat\w*|intentional\w*|same person|same vehicle|same individual|therefore|collu\w*)\b", re.I
)
SPLIT = re.compile(r"\s+(?:and|but|while|yet)\s+|[;.]\s+", re.I)
STATE = re.compile(
    r"(?:(?:grain )?storage |boundary )?(fence gate|gate in the fence|fence|roof vents|"
    r"doors|area|entrance|barrier|main gate|boundary wall|access road)"
    r"(?: at the grain (?:store|storage))? (?:is |are |was |were )?(not )?(?:now )?"
    r"(intact|damaged|shut|closed|open|locked|unlocked|clear|empty|down|up)"
)
VALUES = {
    "shut": ("closed", True),
    "open": ("closed", False),
    "unlocked": ("locked", False),
    "damaged": ("intact", False),
    "up": ("down", False),
}
PLACE = r"(gate [a-z0-9]|zone [a-z0-9])"


@dataclass(frozen=True)
class Fact:
    subject: str
    predicate: str
    positive: bool = True
    place: str | None = None


def normalize(s: str) -> str:
    return " ".join(s.casefold().strip(" .").split())


def parse(raw: str) -> Fact | None:
    t = normalize(raw)
    outer = t.startswith("it is not true that ")
    t = t.removeprefix("it is not true that ").removeprefix("the ")
    if m := STATE.fullmatch(t):
        if t.startswith("boundary ") and not t.startswith(("boundary fence ", "boundary wall ")):
            return None
        if ("storage " in t or " at the grain " in t) and m[1] not in ("doors", "roof vents"):
            return None
        subject, negative, word = m.groups()
        attr, polarity = VALUES.get(word, (word, True))
        return Fact(
            "fence gate" if subject == "gate in the fence" else subject,
            attr,
            polarity ^ bool(negative) ^ outer,
        )
    if outer:
        return None
    # Bind both noun orders to the same named place, never just the noun.
    t = re.sub(r"\b(barrier|entrance) at (gate [a-z0-9]|zone [a-z0-9])$", r"\2 \1", t)
    if m := re.fullmatch(
        r"(?:a person|someone) (?:was standing|stood|standing) (?:beside|next to|at) (?:the )?"
        + PLACE
        + " barrier",
        t,
    ):
        return Fact("person", "standing by barrier", True, m[1])
    if m := re.fullmatch(
        r"(?:a person|someone) (?:was walking|walking|walked) along the fence near " + PLACE, t
    ):
        return Fact("person", "walking along fence", True, m[1])
    if m := re.fullmatch(
        r"(nobody|no one|someone) (?:was )?(?:visible|in view) at (?:the )?" + PLACE + " entrance", t
    ):
        return Fact("person", "visible at entrance", m[1] == "someone", m[2])
    if m := re.fullmatch(PLACE + r" entrance clear, no one in view", t):
        return Fact("person", "visible at entrance", False, m[1])
    return None


def facts(frame: Frame) -> list[Fact]:
    values = [parse(frame.text)]
    if not re.search(
        r"\b(?:if|maybe|possibly|reportedly|unconfirmed|unless|uncertain|perhaps|allegedly)\b",
        frame.text,
        re.I,
    ):
        values.extend(parse(p) for p in re.split(r"[,;]\s*", frame.text))
    return [f for f in values if f and (not f.place or f.place == normalize(frame.place))]


def compare(text: str, m: re.Match[str], frames: list[Frame]) -> Part:
    records = {f.id: f for f in frames}
    a, b = records.get(m[1]), records.get(m[3])
    rel = m[2].casefold()
    rel = {"earlier than": "before", "later than": "after"}.get(rel, rel)
    if not a or not b or (rel in ("before", "after") and (not a.time or not b.time)):
        return Part(statement=text, relation=rel, reason="Missing scoped operand or site time.")
    if rel == "at the same location as":
        holds = normalize(a.place) == normalize(b.place)
        reason = f"Stored place labels in order: {a.place}, {b.place}."
    else:
        assert a.time and b.time
        holds = a.time < b.time if rel == "before" else a.time > b.time
        reason = f"Strict order of site timestamps {a.time.isoformat()} and {b.time.isoformat()}."
    ids = tuple(dict.fromkeys((a.id, b.id)))
    return Part(
        statement=text,
        relation=rel,
        subject=a.id,
        attribute=b.id,
        supporting=ids if holds else (),
        contradicting=() if holds else ids,
        reason=reason,
    )


def observation(text: str, frames: list[Frame], index: dict[str, list[Fact]]) -> Part:
    if match := PAIR.fullmatch(text):
        return compare(text, match, frames)
    if site := re.fullmatch(r"([\w.-]+) (?:was )?(?:recorded |observed )?(not )?at ([\w -]+)", text, re.I):
        for record in frames:
            if record.id == site[1]:
                holds = (normalize(site[3]) == normalize(record.place)) != bool(site[2])
                return Part(
                    statement=text,
                    subject=record.id,
                    relation="location",
                    location=site[3],
                    negated=bool(site[2]),
                    supporting=(record.id,) if holds else (),
                    contradicting=() if holds else (record.id,),
                    reason=f"Frame location: {record.place}.",
                )
    if RISK.search(text):
        return Part(
            statement=text, relation="inference", reason="Identity, intent or coordination is unestablished."
        )
    target = parse(text)
    yes: list[str] = []
    no: list[str] = []
    for frame in frames:
        if normalize(text) == normalize(frame.text) and (
            not target or not target.place or target.place == normalize(frame.place)
        ):
            yes.append(frame.id)
        if target and (not target.place or target.place == normalize(frame.place)):
            for fact in index[frame.id]:
                if (fact.subject, fact.predicate) == (target.subject, target.predicate):
                    (yes if fact.positive == target.positive else no).append(frame.id)
    if no and not yes and len(frames) > 1:
        return Part(
            statement=text,
            relation="scope",
            reason="Multiple observations. Opposite state cannot be bound to one event.",
        )
    return Part(
        statement=text,
        relation="state" if target else "literal",
        subject=target.subject if target else None,
        attribute=target.predicate if target else None,
        location=target.place if target else None,
        negated=bool(target and not target.positive),
        supporting=tuple(dict.fromkeys(yes)),
        contradicting=tuple(dict.fromkeys(no)),
        reason="Opposing recorded polarity."
        if no
        else "Matching recorded observation."
        if yes
        else "No complete predicate match.",
    )


def components(text: str, frames: list[Frame]) -> list[Part]:
    if (
        len(frames) == 1
        and normalize(text) == normalize(frames[0].text)
        and not RISK.search(text)
        and not CAUSAL.search(text)
    ):
        return [
            Part(
                statement=text,
                relation="literal",
                supporting=(frames[0].id,),
                reason="Entire recorded description matches.",
            )
        ]
    index = {f.id: facts(f) for f in frames}
    clauses = SPLIT.split(text.strip().rstrip("."))
    if len(clauses) > 12 or any(not x.strip() for x in clauses):
        return [Part(statement=text, relation="limit", reason="Too many clauses.")]
    results = []
    for clause in clauses:
        if cause := CAUSAL.search(clause):
            for side in (clause[: cause.start()].strip(), clause[cause.end() :].strip()):
                if normalize(side) == "the walking person":
                    ids = tuple(
                        f.id for f in frames if any(x.predicate == "walking along fence" for x in index[f.id])
                    )
                    results.append(
                        Part(
                            statement=side,
                            relation="walking",
                            subject="person",
                            supporting=ids,
                            reason="Walking observation only." if ids else "No matching walker.",
                        )
                    )
                elif normalize(side) == "the area was cleared":
                    results.append(observation("area clear", frames, index))
                    results.append(
                        Part(
                            statement=side,
                            relation="transition",
                            reason="Clear state cannot establish a clearing action.",
                        )
                    )
                else:
                    results.append(observation(side, frames, index))
            results.append(
                Part(statement=clause, relation="cause", reason="The records cannot establish causation.")
            )
        else:
            results.append(observation(clause, frames, index))
    return results
