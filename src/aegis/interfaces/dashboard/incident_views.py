"""Pure view models for Incident Intelligence: queue rows, filters, timeline and evidence graph.

No Streamlit and no database here: everything is computed from records the evidence
reader returned, so it is unit-tested directly. Nothing is inferred or filled in; a
value that is not stored is shown as missing.
"""
from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import datetime

from aegis.application.evidence import FleetIncidents, IncidentDossier, MissionIncidents
from aegis.domain.evidence import DataSource
from aegis.domain.incidents.review import ReviewStatus
from aegis.domain.video import MissionStatus

LEVEL_RANK = {"CRITICAL": 4, "HIGH": 3, "MEDIUM": 2, "LOW": 1}
SOURCES = ("SIMULATED", "RECORDED")
AUTO_STATUSES = ("OPEN", "CLOSED")


# ---------------------------------------------------------------- queue
@dataclass(frozen=True)
class IncidentRow:
    incident_id: str
    mission_id: str
    mission_name: str
    level: str
    title: str
    reason: str
    location: str
    opened_at: datetime
    last_seen: datetime
    closed_at: datetime | None
    auto_status: str
    review: ReviewStatus
    rule_ids: tuple[int, ...]
    hit_count: int
    source: str                      # SIMULATED | RECORDED


def incident_rows(fleet: FleetIncidents) -> list[IncidentRow]:
    rows = []
    for m in fleet.missions:
        source = m.provenance.source.value
        for s in m.incidents:
            i = s.incident
            rows.append(IncidentRow(
                incident_id=i.incident_id, mission_id=i.mission_id, mission_name=m.mission.mission_name,
                level=i.level.name, title=i.title, reason=i.reason, location=i.location,
                opened_at=i.opened_at, last_seen=i.last_seen, closed_at=i.closed_at,
                auto_status=i.auto_status.value, review=s.review_status, rule_ids=i.rule_ids,
                hit_count=len(i.evidence_hit_ids), source=source))
    return sort_queue(rows)


def queue_key(row: IncidentRow) -> tuple[int, int, float, str]:
    """Review NEW first, then severity (highest first), then most recently opened, then ID."""
    return (0 if row.review is ReviewStatus.NEW else 1, -LEVEL_RANK.get(row.level, 0),
            -row.opened_at.timestamp(), row.incident_id)


def sort_queue(rows: Iterable[IncidentRow]) -> list[IncidentRow]:
    return sorted(rows, key=queue_key)


@dataclass(frozen=True)
class IncidentFilter:
    missions: frozenset[str] = field(default_factory=frozenset)
    levels: frozenset[str] = field(default_factory=frozenset)
    auto_status: str | None = None                  # OPEN | CLOSED | None (any)
    review: frozenset[ReviewStatus] = field(default_factory=frozenset)
    locations: frozenset[str] = field(default_factory=frozenset)
    rules: frozenset[int] = field(default_factory=frozenset)
    source: str | None = None                       # SIMULATED | RECORDED | None (any)
    text: str = ""

    @property
    def active(self) -> bool:
        return bool(self.missions or self.levels or self.auto_status or self.review or self.locations
                    or self.rules or self.source or self.text.strip())


def matches(row: IncidentRow, f: IncidentFilter) -> bool:
    text = f.text.strip().lower()
    return ((not f.missions or row.mission_id in f.missions)
            and (not f.levels or row.level in f.levels)
            and (f.auto_status is None or row.auto_status == f.auto_status)
            and (not f.review or row.review in f.review)
            and (not f.locations or row.location in f.locations)
            and (not f.rules or bool(f.rules.intersection(row.rule_ids)))
            and (f.source is None or row.source == f.source)
            and (not text or any(text in v.lower() for v in
                                 (row.incident_id, row.title, row.reason, row.location, row.mission_id))))


def apply_filter(rows: Sequence[IncidentRow], f: IncidentFilter) -> list[IncidentRow]:
    return [r for r in rows if matches(r, f)]


@dataclass(frozen=True)
class FilterOptions:
    missions: tuple[str, ...]
    locations: tuple[str, ...]
    rules: tuple[int, ...]


def filter_options(fleet: FleetIncidents, rows: Sequence[IncidentRow]) -> FilterOptions:
    """Choices come from the stored records (every mission, even one with no incidents)."""
    return FilterOptions(missions=tuple(m.mission.mission_id for m in fleet.missions),
                         locations=tuple(sorted({r.location for r in rows})),
                         rules=tuple(sorted({rule for r in rows for rule in r.rule_ids})))


@dataclass(frozen=True)
class QueueSummary:
    total: int
    awaiting_review: int
    open: int
    by_level: dict[str, int]


def summarise(rows: Sequence[IncidentRow]) -> QueueSummary:
    levels = Counter(r.level for r in rows)
    return QueueSummary(total=len(rows), awaiting_review=sum(r.review is ReviewStatus.NEW for r in rows),
                        open=sum(r.auto_status == "OPEN" for r in rows),
                        by_level={lv: levels.get(lv, 0) for lv in LEVEL_RANK})


# ---------------------------------------------------------------- mission coverage
@dataclass(frozen=True)
class MissionCoverage:
    mission_id: str
    mission_name: str
    status: str
    source: str
    analysed: bool
    incidents: int
    note: str


def coverage(fleet: FleetIncidents) -> list[MissionCoverage]:
    """Per mission: analysed or not, and how many incidents (zero is stated, not hidden)."""
    out = []
    for m in fleet.missions:
        out.append(MissionCoverage(mission_id=m.mission.mission_id, mission_name=m.mission.mission_name,
                                   status=m.mission.status.value, source=m.provenance.source.value,
                                   analysed=m.analysis is not None, incidents=len(m.incidents),
                                   note=_coverage_note(m)))
    return out


def _coverage_note(m: MissionIncidents) -> str:
    if m.analysis is None:
        return "Not analysed: no rule hits or incidents exist yet."
    failed = " The mission ended FAILED." if m.mission.status is MissionStatus.FAILED else ""
    if not m.incidents:
        return f"Analysed: no incident was raised.{failed}"
    return f"Analysed: {len(m.incidents)} incident(s).{failed}"


# ---------------------------------------------------------------- investigation timeline
@dataclass(frozen=True)
class TimelineEvent:
    at: datetime                     # site-local, as stored
    kind: str                        # OPENED | RULE HIT | NOTIFICATION | LAST SEEN | CLOSED
    lane: str                        # chart lane
    level: str | None
    subject_id: str
    text: str
    frame_id: str | None = None


_KIND_ORDER = {"OPENED": 0, "RULE HIT": 1, "NOTIFICATION": 2, "LAST SEEN": 3, "CLOSED": 4}


def timeline(d: IncidentDossier) -> list[TimelineEvent]:
    """Every site-local event of the incident, in time order. Review actions are system time
    (UTC) and are listed separately, never on this axis."""
    i = d.incident
    events = [TimelineEvent(i.opened_at, "OPENED", "Incident", i.level.name, i.incident_id,
                            f"Opened at {i.location}")]
    for h in d.hits:
        events.append(TimelineEvent(h.timestamp, "RULE HIT", f"Rule {h.rule_id} · {h.rule_name}",
                                    h.level.name, h.hit_id, h.title, h.frame_id))
    for n in d.notifications:
        events.append(TimelineEvent(n.timestamp, "NOTIFICATION", "Notifications", n.level.name,
                                    n.notification_id, f"{n.kind.value}: {n.title}", n.frame_id))
    events.append(TimelineEvent(i.last_seen, "LAST SEEN", "Incident", None, i.incident_id,
                                "Last supporting frame"))
    if i.closed_at is not None:
        events.append(TimelineEvent(i.closed_at, "CLOSED", "Incident", None, i.incident_id,
                                    "Closed automatically after the quiet period"))
    return sorted(events, key=lambda e: (e.at, _KIND_ORDER[e.kind], e.subject_id))


# ---------------------------------------------------------------- evidence graph
MAX_PER_COLUMN = 12
COLUMNS = ("Rules", "Rule hits", "Frames", "Telemetry · notifications")


@dataclass(frozen=True)
class GraphNode:
    id: str
    label: str
    col: int
    kind: str                         # incident | rule | hit | frame | telemetry | notification | more
    level: str | None = None


@dataclass(frozen=True)
class EvidenceGraph:
    nodes: tuple[GraphNode, ...]
    edges: tuple[tuple[str, str], ...]
    hidden: dict[str, int]            # column name -> nodes left out (shown as "+N more")

    def payload(self) -> dict[str, object]:
        return {"columns": list(COLUMNS),
                "nodes": [{"id": n.id, "label": n.label, "col": n.col, "kind": n.kind, "level": n.level or ""}
                          for n in self.nodes],
                "edges": [list(e) for e in self.edges]}

    @property
    def rows(self) -> int:
        return max(Counter(n.col for n in self.nodes).values(), default=1)


def _short(evidence_id: str, mission_id: str) -> str:
    """Graph label: drop the mission prefix that every ID in the dossier shares."""
    prefix = f"{mission_id}-"
    return evidence_id[len(prefix):] if evidence_id.startswith(prefix) else evidence_id


def evidence_graph(d: IncidentDossier) -> EvidenceGraph:
    """Rules → rule hits → frames → telemetry and notifications of one incident, from stored IDs only
    (the incident itself is the page's subject, so it is not drawn).

    Columns longer than ``MAX_PER_COLUMN`` keep their first entries (time order) and end with a
    "+N more" node; the evidence chain and tables below list everything.
    """
    i, mid = d.incident, d.incident.mission_id
    nodes: list[GraphNode] = []
    edges: list[tuple[str, str]] = []
    hidden: dict[str, int] = {}

    def column(col: int, items: list[GraphNode]) -> set[str]:
        shown = items[:MAX_PER_COLUMN]
        nodes.extend(shown)
        if len(items) > len(shown):
            hidden[COLUMNS[col]] = len(items) - len(shown)
            nodes.append(GraphNode(f"more:{col}", f"+{len(items) - len(shown)} more", col, "more"))
        return {n.id for n in shown}

    rule_name = {h.rule_id: h.rule_name for h in d.hits}
    rules = column(0, [GraphNode(f"rule:{r}", f"Rule {r} · {rule_name.get(r, '')}".rstrip(" ·"), 0, "rule")
                       for r in i.rule_ids])
    hits = column(1, [GraphNode(h.hit_id, _short(h.hit_id, mid), 1, "hit", h.level.name) for h in d.hits])
    frames = column(2, [GraphNode(f.frame.frame_id, _short(f.frame.frame_id, mid), 2, "frame") for f in d.frames])
    telemetry_ids = list(dict.fromkeys(t.telemetry_id for f in d.frames for t in f.telemetry))
    last = column(3, [GraphNode(t, _short(t, mid), 3, "telemetry") for t in telemetry_ids]
                  + [GraphNode(n.notification_id, _short(n.notification_id, mid), 3, "notification", n.level.name)
                     for n in d.notifications])

    def link(a: str, b: str, left: set[str], right: set[str]) -> None:
        if a in left and b in right and (a, b) not in edges:
            edges.append((a, b))

    for h in d.hits:
        link(f"rule:{h.rule_id}", h.hit_id, rules, hits)
        link(h.hit_id, h.frame_id, hits, frames)
    for f in d.frames:
        for t in f.telemetry:
            link(f.frame.frame_id, t.telemetry_id, frames, last)
    for n in d.notifications:
        link(n.hit_id, n.notification_id, hits, last)
    return EvidenceGraph(nodes=tuple(nodes), edges=tuple(edges), hidden=hidden)


def evidence_kind(evidence_id: str, graph: EvidenceGraph) -> str | None:
    return next((n.kind for n in graph.nodes if n.id == evidence_id), None)


def is_simulated(source: str) -> bool:
    return source == DataSource.SIMULATED.value
