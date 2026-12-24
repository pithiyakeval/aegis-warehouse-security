"""Trusted retrieval boundary and validated, immutable verification output."""

import re
from datetime import datetime
from typing import Final, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from aegis.application.analyst.schemas import EvidenceRef, Verification
from aegis.core.investigation_budget import Budget

VERSION = "m5.1.0"
S: Final = "SUPPORTED"
P: Final = "PARTIALLY_SUPPORTED"
C: Final = "CONTRADICTED"
U: Final = "INCONCLUSIVE"


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)


class Source(Strict):
    source_mission: str
    eligible: bool
    record: EvidenceRef


class Frame(Strict):
    id: str
    text: str
    place: str
    time: datetime | None


def local_time(raw: str) -> datetime:
    if not re.fullmatch(r"\d{4}-\d\d-\d\d[T ]\d\d:\d\d:\d\d(?:\.\d{1,6})?", raw):
        raise ValueError("site timestamp required")
    return datetime.fromisoformat(raw)


def resolve(mission: str, eid: str, src: Source) -> Frame:
    r = src.record
    if (
        not src.eligible
        or src.source_mission != mission
        or r.evidence_id != eid
        or not re.fullmatch(re.escape(mission) + r"-F[0-9]{6,12}", eid)
        or r.kind != "FRAME"
        or r.origin != "STORED_RECORD"
    ):
        raise ValueError("out of scope or wrong source")
    place = r.details.get("location")
    text = r.details.get("description")
    if not isinstance(place, str) or not place.strip() or len(place) > 128:
        raise ValueError("bad location")
    if not isinstance(text, str) or not text.strip() or len(text) > 2000:
        raise ValueError("bad description")
    if not r.summary.startswith(f"{place}: {text}") or r.summary[len(place) + 2 + len(text) :][:12] not in (
        "",
        " Telemetry: ",
    ):
        raise ValueError("inconsistent source")
    if re.search(
        r"ignore (?:all |the )?(?:previous|prior)|system prompt|return supported|override instructions",
        r.summary,
        re.I,
    ):
        raise ValueError("instruction-like data")
    return Frame(
        id=eid, text=text, place=place, time=None if r.occurred_at is None else local_time(r.occurred_at)
    )


def gate(
    mission: str, ids: list[str], sources: list[Source], budget: Budget
) -> tuple[list[Frame], list[str]]:
    if not mission.strip() or len(sources) > 20:
        raise ValueError("invalid input bounds")
    accepted: list[Frame] = []
    rejected: list[str] = []
    for eid in dict.fromkeys(ids):
        budget.check(verification=True)
        hits = [s for s in sources if s.record.evidence_id == eid]
        try:
            if len(hits) != 1:
                raise ValueError("missing or duplicate source")
            accepted.append(resolve(mission, eid, hits[0]))
        except ValueError:
            rejected.append(eid)
    return accepted, rejected


class Part(Strict):
    statement: str
    relation: str
    subject: str | None = None
    attribute: str | None = None
    location: str | None = None
    negated: bool = False
    supporting: tuple[str, ...] = ()
    contradicting: tuple[str, ...] = ()
    reason: str

    @property
    def disputed(self) -> bool:
        return bool(self.contradicting)


class Result(Strict):
    version: Literal["m5.1.0"] = "m5.1.0"
    title: str
    statement: str
    mission: str
    decision: Verification
    components: tuple[Part, ...]
    rejected: tuple[str, ...]
    unsupported: tuple[str, ...]
    rationale: str
    duration_ms: float = Field(ge=0, allow_inf_nan=False)
    review: bool

    @model_validator(mode="after")
    def validate_trace(self) -> "Result":
        for part in self.components:
            for eid in part.supporting + part.contradicting:
                if eid in self.rejected or not eid.startswith(self.mission + "-F"):
                    raise ValueError("invalid attribution")
        if self.decision == S and (
            self.rejected
            or self.unsupported
            or not self.components
            or any(p.disputed or not p.supporting for p in self.components)
        ):
            raise ValueError("incomplete support")
        return self
