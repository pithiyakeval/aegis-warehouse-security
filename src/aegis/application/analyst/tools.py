"""The analyst's nine read-only evidence tools.

Every tool validates its arguments (Pydantic, unknown fields refused), calls an existing
application service (``MissionQueries`` or ``EvidenceService``: the same read path as the API
and dashboard), and returns compact JSON-ready data with evidence IDs, site-local
timestamps and provenance. There is no SQL, no write and no arbitrary function: the agent
can call only the names in ``TOOL_SPECS``.

Every tool is scoped to the mission under investigation: the mission ID is injected by the
agent, never chosen by the model, and IDs from another mission are refused. No tool takes a
``mission_id`` argument. A model that sends one anyway (a common habit) is tolerated only when
it names the mission under investigation; it is then dropped before validation. Any other
mission ID is refused with an explanation, so the scope can never be widened by an argument.
"""

from __future__ import annotations

import json
import logging
import re
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from aegis.application.evidence import EvidenceService, FrameRecord
from aegis.application.video_queries import FrameView, MissionQueries
from aegis.core.exceptions import (
    AegisError,
    AmbiguousEvidenceIdError,
    DatabaseUnavailableError,
    EvidenceNotFoundError,
    MissionNotFoundError,
    SessionScopedEvidenceError,
)
from aegis.domain.evidence import EventKind, EventQuery, Provenance
from aegis.domain.incidents.records import IncidentAutoStatus
from aegis.domain.locations import location_codes
from aegis.domain.observations import OBJECT_LABELS
from aegis.domain.security_rules.entities import Level
from aegis.domain.telemetry import TelemetryRecord

log = logging.getLogger(__name__)

MAX_SEARCH_RESULTS = 10
MAX_ARGUMENT_CHARS = 200  # a failed call's arguments are echoed in the trace, clipped to this
SCOPE_ARGUMENT = "mission_id"
TIME_BASIS = "site-local (no UTC offset)"
TELEMETRY_SCOPE = (
    "Telemetry records where the drone was and its state; it does not identify any person or vehicle."
)
CATEGORY_WORDS = frozenset({"person", "people", "vehicle", "animal"})
MAX_TIMELINE_EVENTS = 25
MAX_DOSSIER_FRAMES = 10
MAX_TEXT = 200
MAX_RESULT_CHARS = 3500
SEARCH_POOL = 100  # frames scanned per search term before ranking

LevelName = Literal["LOW", "MEDIUM", "HIGH", "CRITICAL"]
# fmt: off
STOPWORDS = frozenset([
    "a", "activities", "activity", "all", "an", "and", "any", "are", "at", "be", "been", "by",
    "did", "do", "does", "during", "find", "for", "frame", "frames", "from", "give", "how", "in",
    "is", "me", "mission", "near", "of", "on", "or", "show", "suspicious", "that", "the", "their",
    "there", "these", "this", "those", "to", "was", "were", "what", "when", "where", "which",
    "who", "with",
])
# fmt: on

# Fields whose string values are evidence IDs (used to collect citable IDs from tool data).
ID_KEYS = frozenset(
    {
        "mission_id",
        "frame_id",
        "telemetry_id",
        "detection_id",
        "hit_id",
        "incident_id",
        "notification_id",
        "audit_id",
        "evidence_id",
        "subject_id",
    }
)
ID_LIST_KEYS = frozenset({"evidence_hit_ids", "refs", "hit_ids", "frame_ids", "notification_ids"})


class ToolArgumentError(ValueError):
    """The model's arguments were invalid for the tool. Reported back to the model; nothing ran."""


# ---------------------------------------------------------------- argument models
class _Args(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


def _location(value: str | None) -> str | None:
    """Map a location name to the site's code case-insensitively ("gate a" -> "Gate A")."""
    if value is None or not value.strip():
        return None
    wanted = re.sub(r"\s+", " ", value.strip()).lower()
    for code in location_codes():
        if code.lower() == wanted:
            return code
    return value.strip()


class _TimeWindow(_Args):
    start_time: datetime | None = Field(
        default=None, description="Inclusive start, site-local ISO 8601, e.g. 2026-12-08T00:30:00"
    )
    end_time: datetime | None = Field(default=None, description="End, site-local ISO 8601")

    @model_validator(mode="after")
    def _naive_and_ordered(self) -> _TimeWindow:
        for value in (self.start_time, self.end_time):
            if value is not None and value.tzinfo is not None:
                raise ValueError("times are site-local: give them without a UTC offset")
        if self.start_time and self.end_time and self.end_time < self.start_time:
            raise ValueError("end_time is before start_time")
        return self


class SearchFramesArgs(_TimeWindow):
    query: str | None = Field(
        default=None,
        max_length=80,
        description="Words to look for in the frame descriptions, e.g. 'white van' or "
        "'person'. Frames matching more of the words rank first.",
    )
    location: str | None = Field(default=None, max_length=40, description="Location, e.g. 'Gate A'")
    limit: int = Field(default=MAX_SEARCH_RESULTS, ge=1, le=MAX_SEARCH_RESULTS)


class FrameIdArgs(_Args):
    frame_id: str = Field(min_length=3, max_length=120, description="Frame ID, e.g. AEGIS-DEMO-001-F012811")


class NoArgs(_Args):
    pass


class SearchTelemetryArgs(_TimeWindow):
    around_time: datetime | None = Field(
        default=None, description="Site-local time to look around (use instead of start/end)"
    )
    window_seconds: int = Field(
        default=60, ge=1, le=3600, description="Half-width of the window around around_time, in seconds"
    )
    limit: int = Field(default=MAX_SEARCH_RESULTS, ge=1, le=MAX_SEARCH_RESULTS)

    @model_validator(mode="after")
    def _one_kind_of_window(self) -> SearchTelemetryArgs:
        if self.around_time is not None:
            if self.around_time.tzinfo is not None:
                raise ValueError("around_time is site-local: give it without a UTC offset")
            if self.start_time is not None or self.end_time is not None:
                raise ValueError(
                    "give either around_time (with window_seconds) or start_time/end_time, not both"
                )
        return self


class TimelineArgs(_TimeWindow):
    kinds: list[EventKind] | None = Field(
        default=None,
        max_length=10,
        description="Only these event kinds, e.g. ['RULE_HIT', 'INCIDENT_OPENED']",
    )
    limit: int = Field(default=MAX_TIMELINE_EVENTS, ge=1, le=MAX_TIMELINE_EVENTS)
    offset: int = Field(default=0, ge=0, le=10_000)


class EvidenceIdArgs(_Args):
    evidence_id: str = Field(
        min_length=3,
        max_length=120,
        description="Any evidence ID returned by another tool (frame, telemetry, "
        "detection, rule hit, incident, notification)",
    )


class SearchIncidentsArgs(_Args):
    min_level: LevelName | None = Field(default=None, description="Only incidents at this level or higher")
    status: IncidentAutoStatus | None = Field(default=None, description="OPEN or CLOSED (automatic status)")
    location: str | None = Field(default=None, max_length=40, description="Location, e.g. 'Gate A'")
    limit: int = Field(default=MAX_SEARCH_RESULTS, ge=1, le=MAX_SEARCH_RESULTS)


class IncidentIdArgs(_Args):
    incident_id: str = Field(
        min_length=3, max_length=120, description="Incident ID, e.g. AEGIS-DEMO-001-I002"
    )


# ---------------------------------------------------------------- results
@dataclass(frozen=True)
class EvidenceSnippet:
    """A stored fact about one evidence ID, as retrieved by a tool (never generated).

    ``details`` holds the structured stored values behind ``summary`` (e.g. a telemetry record's
    battery, altitude and correlation to a frame). A value the record does not hold is absent
    or None and is listed as missing; it is never filled in.
    """

    evidence_id: str
    kind: str
    occurred_at: str | None
    summary: str
    details: dict[str, Any] = field(default_factory=dict, compare=False)


@dataclass
class ToolResult:
    name: str
    arguments: dict[str, Any]
    ok: bool
    data: dict[str, Any] = field(default_factory=dict)
    error: str | None = None
    evidence_ids: tuple[str, ...] = ()
    timestamps: tuple[str, ...] = ()
    snippets: dict[str, EvidenceSnippet] = field(default_factory=dict)
    limitations: tuple[str, ...] = ()
    duration_ms: int = 0

    def content(self) -> str:
        """What the model sees: the data, or the error. Bounded in size."""
        payload = {"ok": True, **self.data} if self.ok else {"ok": False, "error": self.error}
        return _bounded_json(payload)


# ---------------------------------------------------------------- helpers
def _iso(value: datetime | None) -> str | None:
    return value.isoformat(timespec="seconds") if value else None


def _clip(text: str, limit: int = MAX_TEXT) -> str:
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _provenance(p: Provenance | None) -> dict[str, Any] | None:
    if p is None:
        return None
    return {
        "source": p.source.value,
        "perception": p.perception_modality.value if p.perception_modality else None,
        "method": p.perception_method,
        "simulated_perception": p.simulated_perception,
        "analysis_version": p.analysis_version,
    }


def _telemetry(t: TelemetryRecord) -> dict[str, Any]:
    return {
        "telemetry_id": t.telemetry_id,
        "timestamp": _iso(t.timestamp),
        "location": t.location_id,
        "battery_pct": t.battery_pct,
        "altitude_m": t.altitude_m,
        "latitude": t.latitude,
        "longitude": t.longitude,
        "speed_mps": t.speed_mps,
        "heading_deg": t.heading_deg,
        "missing_fields": list(t.missing_fields),
    }


def _telemetry_row(record: dict[str, Any]) -> dict[str, Any]:
    """A stored telemetry record (as the evidence resolver returns it) in the tools' row shape."""
    sensors = ("battery_pct", "altitude_m", "latitude", "longitude", "speed_mps", "heading_deg")
    return {
        "telemetry_id": record.get("telemetry_id"),
        "timestamp": record.get("timestamp"),
        "location": record.get("location_id"),
        **{k: record.get(k) for k in sensors},
        "missing_fields": [k for k in sensors if record.get(k) is None],
    }


def _number(value: Any, unit: str) -> str:
    """A stored number as stored (31.45 stays 31.45; nothing is rounded away)."""
    return f"{float(value):g}{unit}"


def _relation(link: dict[str, Any]) -> str:
    """How a telemetry record relates in time to the frame it was matched to (stored values only)."""
    quality = str(link.get("quality") or "UNKNOWN")
    if quality == "MISSING" or link.get("telemetry_id") is None:
        return "no telemetry was recorded close enough to the frame (MISSING)"
    offset = link.get("offset_seconds")
    if offset is None:
        when = "time offset not recorded"
    elif float(offset) == 0:
        when = "recorded at the frame's time"
    else:
        when = f"recorded {abs(float(offset)):g} s {'before' if float(offset) < 0 else 'after'} the frame"
    text = f"{quality}: {when}"
    if link.get("location_conflict"):
        text += "; the frame and the telemetry name DIFFERENT zones"
    return text


def telemetry_snippet(
    row: dict[str, Any],
    *,
    mission_id: str | None = None,
    frame_id: str | None = None,
    link: dict[str, Any] | None = None,
    data_origin: str | None = None,
) -> EvidenceSnippet:
    """A factual description of one stored telemetry record, optionally with its frame match.

    Only stored values are used; every sensor value the record lacks is named as not recorded.
    """
    # field -> (label, unit)
    labels: dict[str, tuple[str, str]] = {
        "altitude_m": ("altitude", " m"),
        "battery_pct": ("battery", "%"),
        "speed_mps": ("speed", " m/s"),
        "heading_deg": ("heading", " deg"),
    }
    parts = [
        f"{label} {_number(row[key], unit)}"
        for key, (label, unit) in labels.items()
        if row.get(key) is not None
    ]
    if row.get("latitude") is not None and row.get("longitude") is not None:
        parts.append(f"position {float(row['latitude'])}, {float(row['longitude'])}")  # full stored precision
    missing = [labels[k][0] if k in labels else k for k in row.get("missing_fields") or []]
    missing = list(dict.fromkeys("position" if m in ("latitude", "longitude") else m for m in missing))
    where = f"over {row['location']}" if row.get("location") else "zone not reported"
    text = f"Drone telemetry at {row.get('timestamp')} (site-local), {where}"
    text += f": {', '.join(parts)}." if parts else ": no sensor values recorded."
    if missing:
        text += f" Not recorded: {', '.join(missing)}."
    correlation = None
    if link is not None and frame_id is not None:
        correlation = {
            "frame_id": frame_id,
            "quality": link.get("quality"),
            "offset_seconds": link.get("offset_seconds"),
            "location_conflict": bool(link.get("location_conflict")),
        }
        text += f" Matched to frame {frame_id} ({_relation(link)})."
    if data_origin:
        text += f" Data origin: {data_origin}."
    text += " " + TELEMETRY_SCOPE
    details = {
        "telemetry_id": row.get("telemetry_id"),
        "mission_id": mission_id,
        "timestamp": row.get("timestamp"),
        "time_basis": TIME_BASIS,
        "location": row.get("location"),
        "latitude": row.get("latitude"),
        "longitude": row.get("longitude"),
        "altitude_m": row.get("altitude_m"),
        "battery_pct": row.get("battery_pct"),
        "speed_mps": row.get("speed_mps"),
        "heading_deg": row.get("heading_deg"),
        "missing_fields": list(row.get("missing_fields") or []),
        "correlation": correlation,
        "data_origin": data_origin,
        "source": "stored telemetry record",
    }
    return EvidenceSnippet(str(row.get("telemetry_id")), "TELEMETRY", row.get("timestamp"), text, details)


def _snippet_of(
    t: TelemetryRecord, *, frame_id: str | None = None, link: dict[str, Any] | None = None
) -> EvidenceSnippet:
    origin = t.metadata.get("data_origin")
    return telemetry_snippet(
        _telemetry(t),
        mission_id=t.mission_id,
        frame_id=frame_id,
        link=link,
        data_origin=str(origin) if origin else None,
    )


def _level_name(value: Any) -> str:
    """A stored level as its name: records hold the number (3), tool rows the name ("HIGH")."""
    if isinstance(value, int) and not isinstance(value, bool):
        try:
            return Level(value).name
        except ValueError:
            return str(value)
    return str(value)


def _hit_snippet(h: dict[str, Any]) -> EvidenceSnippet:
    level = _level_name(h.get("level"))
    rule = f"rule {h.get('rule_id')}" + (f" ({h['rule']})" if h.get("rule") else "")
    text = f"{level} {rule}: {h.get('title')}"
    if h.get("incident_id"):
        text += f" (part of incident {h['incident_id']})"
    text += ". Raised by AEGIS's deterministic security rules."
    details = {
        "level": level,
        "rule_id": h.get("rule_id"),
        "frame_id": h.get("frame_id"),
        "incident_id": h.get("incident_id"),
        "source": "automated rule evaluation",
    }
    return EvidenceSnippet(str(h["hit_id"]), "RULE_HIT", h.get("timestamp"), text, details)


def _incident_snippet(
    incident_id: str, level: Any, location: Any, title: Any, opened_at: str | None, status: Any
) -> EvidenceSnippet:
    name = _level_name(level)
    text = f"{name} incident at {location}: {title} (automatic status {status}). Level set by AEGIS's rules."
    details = {
        "level": name,
        "location": location,
        "auto_status": status,
        "source": "automated incident correlation",
    }
    return EvidenceSnippet(incident_id, "INCIDENT", opened_at, text, details)


def _frame_telemetry_snippets(record: FrameRecord) -> dict[str, EvidenceSnippet]:
    """Snippets for the telemetry linked to one frame, each stating its correlation to the frame."""
    link = record.telemetry_link
    link_row = (
        None
        if link is None
        else {
            "quality": link.quality.value,
            "telemetry_id": link.telemetry_id,
            "offset_seconds": link.offset_seconds,
            "location_conflict": link.location_conflict,
        }
    )
    out: dict[str, EvidenceSnippet] = {}
    for t in record.telemetry:
        matched = link_row is not None and link_row["telemetry_id"] == t.telemetry_id
        out[t.telemetry_id] = _snippet_of(
            t, frame_id=record.frame.frame_id if matched else None, link=link_row if matched else None
        )
    return out


def _frame_view(v: FrameView) -> dict[str, Any]:
    f, link = v.frame, v.link
    row: dict[str, Any] = {
        "frame_id": f.frame_id,
        "timestamp": _iso(f.timestamp),
        "location": f.location_id,
        "description": _clip(f.description),
    }
    if link is None:
        row["telemetry"] = None
    else:
        c = link.correlation
        row["telemetry"] = {
            "quality": c.quality.value,
            "telemetry_id": c.telemetry_id,
            "offset_seconds": c.offset_seconds,
            "location_conflict": c.location_conflict,
            "battery_pct": c.telemetry.battery_pct if c.telemetry else None,
            "altitude_m": c.telemetry.altitude_m if c.telemetry else None,
        }
    return row


def _frame_record(r: FrameRecord) -> dict[str, Any]:
    f = r.frame
    link = r.telemetry_link
    return {
        "frame_id": f.frame_id,
        "timestamp": _iso(f.timestamp),
        "location": f.location_id,
        "description": _clip(f.description),
        "telemetry_link": None
        if link is None
        else {
            "quality": link.quality.value,
            "telemetry_id": link.telemetry_id,
            "offset_seconds": link.offset_seconds,
            "location_conflict": link.location_conflict,
        },
        "telemetry": [_telemetry(t) for t in r.telemetry],
        "detections": [
            {
                "detection_id": d.detection_id,
                "object": d.detection.object_type,
                "label": d.detection.label,
                "colour": d.detection.colour,
                "activity": d.detection.activity,
                "unidentified": d.detection.unidentified,
            }
            for d in r.detections
        ],
        "limitations": list(r.limitations),
    }


def _describe_item(
    evidence_id: str, kind: str, record: dict[str, Any], refs: Iterable[str]
) -> EvidenceSnippet:
    """A factual one-line description of any stored evidence record (resolver output)."""
    if kind == "TELEMETRY":
        origin = (record.get("metadata") or {}).get("data_origin")
        return telemetry_snippet(
            _telemetry_row(record),
            mission_id=record.get("mission_id"),
            data_origin=str(origin) if origin else None,
        )
    if kind == "RULE_HIT":
        incident = next((r for r in refs if re.search(r"-I\d+$", r)), None)
        return _hit_snippet({**record, "rule": record.get("rule_name"), "incident_id": incident})
    if kind == "INCIDENT":
        return _incident_snippet(
            evidence_id,
            record.get("level"),
            record.get("location"),
            record.get("title"),
            record.get("opened_at"),
            record.get("auto_status"),
        )
    if kind == "FRAME":
        raw_frame = record.get("frame")
        frame: dict[str, Any] = raw_frame if isinstance(raw_frame, dict) else record
        text = f"{frame.get('location_id')}: {_clip(str(frame.get('description', '')))}"
        link = record.get("telemetry_link")
        if isinstance(link, dict):
            text += f" Telemetry: {_relation(link)}" + (
                f" ({link['telemetry_id']})." if link.get("telemetry_id") else "."
            )
        return EvidenceSnippet(evidence_id, "FRAME", frame.get("timestamp"), text)
    if kind == "DETECTION":
        d = record.get("detection") or {}
        what = " ".join(str(x) for x in (d.get("colour"), d.get("label")) if x)
        text = (
            f"{what or 'object'} ({d.get('object_type')}) read from the TEXT of frame "
            f"{record.get('frame_id')} (simulated perception, not image recognition)"
        )
        if d.get("unidentified"):
            text += "; not identified"
        return EvidenceSnippet(
            evidence_id, "DETECTION", None, text + ".", {"frame_id": record.get("frame_id")}
        )
    if kind == "NOTIFICATION":
        text = (
            f"{record.get('kind')} notification ({_level_name(record.get('level'))}) for incident "
            f"{record.get('incident_id')}: {record.get('title')}"
        )
        return EvidenceSnippet(evidence_id, "NOTIFICATION", record.get("timestamp"), text)
    if kind == "MISSION":
        text = (
            f"Mission {record.get('mission_name')} ({record.get('status')}), "
            f"{record.get('started_at')} to {record.get('ended_at')}"
            + (", SIMULATED data" if record.get("simulated") else "")
        )
        return EvidenceSnippet(evidence_id, "MISSION", record.get("started_at"), text)
    when = next((record.get(k) for k in ("timestamp", "opened_at", "created_at") if record.get(k)), None)
    summary = str(record.get("title") or record.get("description") or record.get("label") or kind)
    return EvidenceSnippet(evidence_id, kind, str(when) if when else None, _clip(summary, 160))


def _bounded_json(payload: dict[str, Any]) -> str:
    text = json.dumps(payload, ensure_ascii=False, default=str)
    if len(text) <= MAX_RESULT_CHARS:
        return text
    trimmed = json.loads(text)
    while len(text) > MAX_RESULT_CHARS:
        lists = [(k, v) for k, v in trimmed.items() if isinstance(v, list) and len(v) > 1]
        if not lists:
            return text[: MAX_RESULT_CHARS - 40] + ' …"truncated"}'
        key, value = max(lists, key=lambda kv: len(json.dumps(kv[1], default=str)))
        trimmed[key] = value[: max(1, len(value) // 2)]
        trimmed["truncated"] = True
        text = json.dumps(trimmed, ensure_ascii=False, default=str)
    return text


def _collect(value: Any, ids: list[str], times: list[str], key: str | None = None) -> None:
    if isinstance(value, dict):
        for k, v in value.items():
            _collect(v, ids, times, k)
    elif isinstance(value, list):
        for v in value:
            _collect(v, ids, times, key if key in ID_LIST_KEYS else None)
    elif isinstance(value, str):
        if key in ID_KEYS or key in ID_LIST_KEYS:
            ids.append(value)
        elif key in {
            "timestamp",
            "occurred_at",
            "opened_at",
            "last_seen",
            "closed_at",
            "started_at",
            "ended_at",
        }:
            times.append(value)


# Short texts for the model prompt (every prompt token costs time on a CPU-only machine).
SCOPE_NOTE = " Scoped to the mission under investigation (no mission_id argument)."
PROMPT_DESCRIPTION = {
    "search_frames": "Find frames by words in their text descriptions, location and/or time window."
    + SCOPE_NOTE,
    "get_frame_details": "One frame by frame_id: description, detections, matched telemetry, rule hits, "
    "incidents.",
    "get_mission_details": "Mission metadata, counts and analysis status. Takes no arguments.",
    "search_telemetry": "Drone telemetry (position, altitude, battery, speed) around one time OR in a "
    "start/end window." + SCOPE_NOTE,
    "get_mission_timeline": "Mission events in order, optionally filtered by kind and time." + SCOPE_NOTE,
    "get_correlated_evidence": "Resolve any evidence ID from an earlier result to its stored record and "
    "linked IDs.",
    "search_incidents": "Stored incidents, most severe first; optional filters min_level, status, location."
    + SCOPE_NOTE,
    "get_incident_details": "One incident by incident_id: rule hits, rule facts, frames, telemetry, "
    "notifications.",
    "get_mission_summary": "Mission overview with incidents by severity. Takes no arguments.",
}
FIELD_HINT = {
    "query": "keywords, e.g. 'van' or 'person'",
    "location": "e.g. 'Gate A'",
    "start_time": "site-local time, e.g. 2026-12-08T00:37:00",
    "end_time": "site-local time",
    "around_time": "site-local time; not together with start_time/end_time",
    "window_seconds": "seconds either side of around_time",
    "frame_id": "e.g. AEGIS-DEMO-001-F012811",
    "incident_id": "e.g. AEGIS-DEMO-001-I002",
    "evidence_id": "an ID from a tool result",
    "min_level": "lowest level to include",
    "status": "automatic incident status",
    "kinds": "event kinds to include",
    "limit": "maximum results",
    "offset": "results to skip",
}
# Constraint keywords copied from the full schema: only ones in the JSON-schema subset Gemini
# documents for function parameters (Groq and Ollama accept standard JSON schema). Text length
# limits are stated in the description instead.
_BOUNDS = ("minimum", "maximum", "maxItems")


def _compact_schema(model: type[BaseModel]) -> dict[str, Any]:
    """A small JSON schema for the model prompt: type, enum, bounds and description per field.

    Pydantic's full schema (titles, anyOf-null, $defs) is several times larger, and on a
    CPU-only machine every prompt token costs time. Validation still uses the full model;
    this schema states the same accepted arguments, bounds, and that nothing else is accepted.
    """
    full = model.model_json_schema()
    defs = full.get("$defs", {})
    properties: dict[str, Any] = {}
    for name, prop in full.get("properties", {}).items():
        variants = [v for v in prop.get("anyOf", [prop]) if v.get("type") != "null"]
        base = variants[0] if variants else {}
        if "$ref" in base:
            base = defs.get(base["$ref"].rsplit("/", 1)[-1], {})
        compact: dict[str, Any] = {"type": base.get("type", "string")}
        if base.get("type") == "array":
            item = base.get("items", {})
            if "$ref" in item:
                item = defs.get(item["$ref"].rsplit("/", 1)[-1], {})
            compact["items"] = {k: v for k, v in item.items() if k in ("type", "enum")}
        if "enum" in base:
            compact["enum"] = base["enum"]
        for key in _BOUNDS:
            source = prop if key in prop else base
            if key in source and source[key] is not None:
                compact[key] = source[key]
        hint = FIELD_HINT.get(name)
        if base.get("maxLength") is not None:
            hint = f"{hint + '; ' if hint else ''}at most {base['maxLength']} characters"
        if hint:
            compact["description"] = hint
        properties[name] = compact
    return {
        "type": "object",
        "properties": properties,
        "required": list(full.get("required", [])),
        "additionalProperties": False,
    }


def _significant_words(query: str) -> list[str]:
    """Search terms from a query. A category word (person, vehicle, animal; singular or plural)
    also searches every label of that category in the domain vocabulary, e.g. vehicle -> van, truck."""
    words = [w for w in re.findall(r"[A-Za-z0-9]+", query.lower()) if len(w) > 2 and w not in STOPWORDS][:5]
    terms: list[str] = []
    for word in words:
        terms.append(word)
        category = OBJECT_LABELS.get(word) or OBJECT_LABELS.get(word.rstrip("s"))
        if category is not None and word.rstrip("s") in CATEGORY_WORDS:
            terms += [label for label, kind in OBJECT_LABELS.items() if kind == category]
    return list(dict.fromkeys(terms))[:16]


def _clipped_arguments(arguments: Any) -> dict[str, Any]:
    """A failed call's arguments for the trace: at most 10 keys, long text clipped (model input)."""
    if not isinstance(arguments, dict):
        return {}
    out: dict[str, Any] = {}
    for key, value in list(arguments.items())[:10]:
        text = value if isinstance(value, int | float | bool) or value is None else str(value)
        out[str(key)[:40]] = _clip(text, MAX_ARGUMENT_CHARS) if isinstance(text, str) else text
    return out


def _argument_problems(tool: _Tool, exc: ValidationError) -> str:
    """A validation failure the model can act on: what was wrong and which arguments exist."""
    problems = []
    for e in exc.errors()[:5]:
        where = ".".join(map(str, e["loc"])) or "arguments"
        if e["type"] == "extra_forbidden":
            problems.append(f"{where}: not an argument of {tool.name}")
        else:
            problems.append(f"{where}: {e['msg']}")
    accepted = list(tool.args.model_fields)
    hint = (
        f" Accepted arguments: {', '.join(accepted)}."
        if accepted
        else f" {tool.name} takes no arguments: send {{}}."
    )
    return "Invalid arguments: " + "; ".join(problems) + "." + hint


# ---------------------------------------------------------------- the tools
@dataclass(frozen=True)
class _Tool:
    name: str
    description: str
    args: type[_Args]
    run: Callable[[AnalystTools, str, Any], dict[str, Any]]


class AnalystTools:
    """Executes validated tool calls against the application services, scoped to one mission."""

    def __init__(self, queries: MissionQueries, evidence: EvidenceService) -> None:
        self._queries = queries
        self._evidence = evidence

    # ---------------------------------------------------------- public
    @staticmethod
    def specs() -> list[dict[str, Any]]:
        """Function schemas in the OpenAI-style tool format (accepted by Ollama and Groq)."""
        return [
            {
                "type": "function",
                "function": {
                    "name": t.name,
                    "description": PROMPT_DESCRIPTION[t.name],
                    "parameters": _compact_schema(t.args),
                },
            }
            for t in TOOLS.values()
        ]

    def execute(self, name: str, arguments: dict[str, Any], *, mission_id: str) -> ToolResult:
        started = time.perf_counter()
        tool = TOOLS.get(name)
        if tool is None:
            return self._failed(
                name, arguments, f"Unknown tool '{name}'. Allowed: {', '.join(TOOLS)}.", started
            )
        if not isinstance(arguments, dict):
            return self._failed(
                name, {}, "Invalid arguments: send a JSON object of named arguments.", started
            )
        scoped = dict(arguments)
        if SCOPE_ARGUMENT in scoped and SCOPE_ARGUMENT not in tool.args.model_fields:
            given = scoped.pop(SCOPE_ARGUMENT)
            if str(given).strip() != mission_id:
                return self._failed(
                    name,
                    arguments,
                    f"Invalid arguments: mission_id: this investigation is fixed to mission {mission_id}; "
                    "tools cannot read another mission. Omit mission_id (no tool takes it).",
                    started,
                )
        try:
            args = tool.args.model_validate(scoped)
        except ValidationError as exc:
            return self._failed(name, arguments, _argument_problems(tool, exc), started)
        try:
            data = tool.run(self, mission_id, args)
        except ToolArgumentError as exc:
            return self._failed(name, arguments, str(exc), started)
        except AmbiguousEvidenceIdError as exc:
            return self._failed(name, arguments, f"{exc} Candidates: {list(exc.candidates)}", started)
        except (EvidenceNotFoundError, SessionScopedEvidenceError, MissionNotFoundError) as exc:
            return self._failed(name, arguments, f"Not found: {exc}", started)
        except DatabaseUnavailableError:
            log.warning("analyst tool could not reach the database", extra={"tool": name})
            return self._failed(
                name,
                arguments,
                "The evidence database is temporarily unavailable; nothing was read.",
                started,
            )
        except ValueError as exc:
            return self._failed(name, arguments, f"Invalid request: {exc}", started)
        except AegisError as exc:
            return self._failed(name, arguments, f"The evidence service refused the request: {exc}", started)
        except Exception as exc:  # a bug or a driver error: report it to the model without internals
            log.error(
                "analyst tool failed unexpectedly",
                extra={"tool": name, "error_type": type(exc).__name__},
                exc_info=True,
            )
            return self._failed(
                name, arguments, "The tool failed with an internal error (logged); nothing was read.", started
            )
        ids: list[str] = []
        times: list[str] = []
        _collect(data, ids, times)
        snippets = data.pop("_snippets", {})
        limitations = tuple(data.get("limitations") or ())
        return ToolResult(
            name=name,
            arguments=args.model_dump(mode="json", exclude_none=True),
            ok=True,
            data=data,
            evidence_ids=tuple(dict.fromkeys(ids)),
            timestamps=tuple(dict.fromkeys(times)),
            snippets=snippets,
            limitations=limitations,
            duration_ms=int((time.perf_counter() - started) * 1000),
        )

    def describe(self, evidence_id: str, mission_id: str) -> EvidenceSnippet | None:
        """The stored facts behind one evidence ID of this mission, or None (not stored, ambiguous,
        another mission, or the database is unavailable). Used for cited IDs that no tool described."""
        try:
            if evidence_id == mission_id:
                own: dict[str, EvidenceSnippet] = self._mission_details(mission_id, NoArgs())["_snippets"]
                return own.get(mission_id)
            item = self._evidence.resolve(evidence_id)
        except AegisError:
            return None
        if item.mission_id != mission_id:
            return None
        return _describe_item(item.evidence_id, item.kind.value, item.record, item.refs)

    def exists(self, evidence_id: str, mission_id: str) -> bool:
        """True if the ID names exactly one stored record of this mission (used to re-verify citations)."""
        if evidence_id == mission_id:
            return self._queries.get_mission(mission_id) is not None
        try:
            item = self._evidence.resolve(evidence_id)
        except AegisError:
            return False
        return item.mission_id == mission_id

    @staticmethod
    def _failed(name: str, arguments: dict[str, Any], error: str, started: float) -> ToolResult:
        return ToolResult(
            name=name,
            arguments=_clipped_arguments(arguments),
            ok=False,
            error=error,
            duration_ms=int((time.perf_counter() - started) * 1000),
        )

    def _own(self, mission_id: str, other: str | None, what: str) -> None:
        if other is not None and other != mission_id:
            raise ToolArgumentError(
                f"{what} belongs to mission {other}, not to the mission under investigation ({mission_id})."
            )

    # ---------------------------------------------------------- 1. search_frames
    def _search_frames(self, mission_id: str, a: SearchFramesArgs) -> dict[str, Any]:
        location = _location(a.location)
        common: dict[str, Any] = {
            "mission_id": mission_id,
            "start": a.start_time,
            "end": a.end_time,
            "location_id": location,
        }
        terms: list[str] = []
        if a.query:
            phrase = self._queries.search_frames(text=a.query, limit=SEARCH_POOL, **common)
            if phrase.total:
                matched = {v.frame.frame_id: (v, [a.query]) for v in phrase.items}
                terms = [a.query]
            else:
                terms = _significant_words(a.query)
                matched = {}
                for term in terms:
                    for v in self._queries.search_frames(text=term, limit=SEARCH_POOL, **common).items:
                        matched.setdefault(v.frame.frame_id, (v, []))[1].append(term)
            ranked = sorted(matched.values(), key=lambda m: (-len(m[1]), m[0].frame.timestamp))
            total = len(ranked)
            rows: list[dict[str, Any]] = [
                {**_frame_view(v), "matched_terms": hits} for v, hits in ranked[: a.limit]
            ]
            rows.sort(key=lambda r: r["timestamp"])
            views = {v.frame.frame_id: v for v, _ in ranked[: a.limit]}
        else:
            page = self._queries.search_frames(limit=a.limit, **common)
            total, rows = page.total, [_frame_view(v) for v in page.items]
            views = {v.frame.frame_id: v for v in page.items}
        snippets = {
            r["frame_id"]: EvidenceSnippet(
                r["frame_id"], "FRAME", r["timestamp"], f"{r['location']}: {r['description']}"
            )
            for r in rows
        }
        for frame_id in (r["frame_id"] for r in rows):
            view = views.get(frame_id)
            if view is None or view.link is None or view.link.correlation.telemetry is None:
                continue
            c = view.link.correlation
            linked = view.link.correlation.telemetry
            snippets[linked.telemetry_id] = _snippet_of(
                linked,
                frame_id=frame_id,
                link={
                    "quality": c.quality.value,
                    "telemetry_id": c.telemetry_id,
                    "offset_seconds": c.offset_seconds,
                    "location_conflict": c.location_conflict,
                },
            )
        note = (
            "Search is literal word matching over the frame TEXT descriptions (simulated perception), "
            "not visual recognition. Similar descriptions do not prove the same real-world object."
        )
        return {
            "total_matches": total,
            "returned": len(rows),
            "search_terms": terms,
            "location": location,
            "frames": rows,
            "limitations": [note],
            "_snippets": snippets,
        }

    # ---------------------------------------------------------- 2. get_frame_details
    def _frame_details(self, mission_id: str, a: FrameIdArgs) -> dict[str, Any]:
        e = self._evidence.frame_evidence(a.frame_id)
        self._own(mission_id, e.record.frame.mission_id, f"Frame {a.frame_id}")
        frame = _frame_record(e.record)
        hits: list[dict[str, Any]] = [
            {
                "hit_id": h.hit_id,
                "rule_id": h.rule_id,
                "rule": h.rule_name,
                "level": h.level.name,
                "title": h.title,
                "reason": h.reason,
                "timestamp": _iso(h.timestamp),
                "incident_id": e.incident_of_hit.get(h.hit_id),
            }
            for h in e.hits
        ]
        snippets = {
            frame["frame_id"]: EvidenceSnippet(
                frame["frame_id"], "FRAME", frame["timestamp"], f"{frame['location']}: {frame['description']}"
            )
        }
        for h in hits:
            snippets[h["hit_id"]] = _hit_snippet(h)
        snippets.update(_frame_telemetry_snippets(e.record))
        for d in frame["detections"]:
            snippets[d["detection_id"]] = EvidenceSnippet(
                d["detection_id"],
                "DETECTION",
                frame["timestamp"],
                f"{d['colour'] + ' ' if d['colour'] else ''}{d['label']} ({d['object']}) "
                "read from frame text",
            )
        return {
            "frame": frame,
            "rule_hits": hits,
            "basis": [
                {
                    "hit_id": b.hit_id,
                    "kind": b.kind.value,
                    "evidence_id": b.evidence_id,
                    "facts": dict(b.facts),
                }
                for b in e.basis
            ],
            "notifications": [
                {
                    "notification_id": n.notification_id,
                    "kind": n.kind.value,
                    "incident_id": n.incident_id,
                    "level": n.level.name,
                    "title": n.title,
                    "timestamp": _iso(n.timestamp),
                }
                for n in e.notifications
            ],
            "provenance": _provenance(e.provenance),
            "limitations": frame["limitations"],
            "_snippets": snippets,
        }

    # ---------------------------------------------------------- 3. get_mission_details
    def _mission_details(self, mission_id: str, a: NoArgs) -> dict[str, Any]:
        summary = self._queries.get_mission(mission_id)
        if summary is None:
            raise MissionNotFoundError(mission_id)
        m = summary.mission
        ev = self._evidence.mission_evidence(mission_id)
        header = ev.analysis
        counts = summary.correlation_counts
        return {
            "mission": {
                "mission_id": m.mission_id,
                "name": m.mission_name,
                "drone_id": m.drone_id,
                "property_id": m.property_id,
                "status": m.status.value,
                "started_at": _iso(m.started_at),
                "ended_at": _iso(m.ended_at),
                "simulated": m.simulated,
                "frame_count": m.frame_count,
                "telemetry_count": summary.telemetry_count,
                "correlation": {q.value: n for q, n in counts.items()},
            },
            "analysis": None
            if header is None
            else {
                "analysis_version": header.analysis_version,
                "reader": header.reader,
                "perception": header.perception_modality.value,
                "analysed_at": _iso(header.analysed_at),
                "detections": header.detection_count,
                "rule_hits": header.hit_count,
                "incidents": header.incident_count,
                "notifications": header.notification_count,
            },
            "provenance": _provenance(ev.provenance),
            "limitations": list(ev.limitations),
            "_snippets": {
                m.mission_id: EvidenceSnippet(
                    m.mission_id, "MISSION", _iso(m.started_at), f"{m.mission_name} ({m.status.value})"
                )
            },
        }

    # ---------------------------------------------------------- 4. search_telemetry
    def _search_telemetry(self, mission_id: str, a: SearchTelemetryArgs) -> dict[str, Any]:
        start, end = a.start_time, a.end_time
        if a.around_time is not None:
            start = a.around_time - timedelta(seconds=a.window_seconds)
            end = a.around_time + timedelta(seconds=a.window_seconds)
        page = self._queries.telemetry(mission_id, start=start, end=end, limit=a.limit)
        rows = [_telemetry(t) for t in page.items]
        snippets = {t.telemetry_id: _snippet_of(t) for t in page.items}
        limitations = [
            "Telemetry corroborates where and when the drone was; it says nothing about who or what "
            "was seen.",
            "These records are not matched to frames here; use get_frame_details for a frame's "
            "correlation (EXACT, APPROXIMATE or MISSING).",
        ]
        incomplete = sorted({f for r in rows for f in r["missing_fields"]})
        if incomplete:
            limitations.append(f"Some records do not report: {', '.join(incomplete)} (shown as null).")
        if not rows:
            limitations.append(
                "No telemetry is stored in this window; that is not evidence the drone was absent."
            )
        return {
            "total_matches": page.total,
            "returned": len(rows),
            "window": [_iso(start), _iso(end)],
            "time_basis": TIME_BASIS,
            "telemetry": rows,
            "limitations": limitations,
            "_snippets": snippets,
        }

    # ---------------------------------------------------------- 5. get_mission_timeline
    def _timeline(self, mission_id: str, a: TimelineArgs) -> dict[str, Any]:
        query = EventQuery(kinds=frozenset(a.kinds) if a.kinds else None, start=a.start_time, end=a.end_time)
        page = self._evidence.events(mission_id, query, limit=a.limit, offset=a.offset)
        rows: list[dict[str, Any]] = [
            {
                "event_id": e.event_id,
                "kind": e.kind.value,
                "occurred_at": _iso(e.occurred_at),
                "subject_id": e.subject_id,
                "summary": _clip(e.summary, 160),
                "refs": list(e.refs),
            }
            for e in page.items
        ]
        snippets = {
            r["subject_id"]: EvidenceSnippet(r["subject_id"], r["kind"], r["occurred_at"], r["summary"])
            for r in rows
        }
        return {
            "total_events": page.total,
            "returned": len(rows),
            "offset": a.offset,
            "events": rows,
            "limitations": ["The timeline is derived from stored records on request; site-local times."],
            "_snippets": snippets,
        }

    # ---------------------------------------------------------- 6. get_correlated_evidence
    def _correlated(self, mission_id: str, a: EvidenceIdArgs) -> dict[str, Any]:
        item = self._evidence.resolve(a.evidence_id)
        self._own(mission_id, item.mission_id, f"Evidence {a.evidence_id}")
        record: dict[str, Any] = {
            k: (_clip(v) if isinstance(v, str) else v)
            for k, v in item.record.items()
            if k not in {"metadata", "settings"}
        }
        linked: dict[str, Any] = {}
        if item.kind.value == "FRAME":
            raw_frame = record.get("frame")
            frame: dict[str, Any] = raw_frame if isinstance(raw_frame, dict) else {}
            linked["telemetry"] = record.get("telemetry")
            linked["telemetry_link"] = record.get("telemetry_link")
            record = {
                "frame_id": frame.get("frame_id"),
                "timestamp": frame.get("timestamp"),
                "location": frame.get("location_id"),
                "description": _clip(str(frame.get("description", ""))),
            }
        return {
            "evidence_id": item.evidence_id,
            "kind": item.kind.value,
            "record": record,
            **linked,
            "refs": list(item.refs),
            "provenance": _provenance(item.provenance),
            "limitations": []
            if item.provenance is None or not item.provenance.simulated_perception
            else ["Detections were read from frame TEXT (simulated perception), not from images."],
            "_snippets": {
                item.evidence_id: _describe_item(item.evidence_id, item.kind.value, item.record, item.refs)
            },
        }

    # ---------------------------------------------------------- 7. search_incidents
    def _search_incidents(self, mission_id: str, a: SearchIncidentsArgs) -> dict[str, Any]:
        location = _location(a.location)
        page = self._evidence.list_incidents(
            mission_id, min_level=Level[a.min_level] if a.min_level else None, auto_status=a.status, limit=100
        )
        items = [s for s in page.items if location is None or s.incident.location.lower() == location.lower()]
        items.sort(key=lambda s: (-s.incident.level, s.incident.opened_at))
        rows: list[dict[str, Any]] = [
            {
                "incident_id": i.incident_id,
                "level": i.level.name,
                "title": i.title,
                "location": i.location,
                "reason": _clip(i.reason, 200),
                "opened_at": _iso(i.opened_at),
                "last_seen": _iso(i.last_seen),
                "auto_status": i.auto_status.value,
                "closed_at": _iso(i.closed_at),
                "rule_ids": list(i.rule_ids),
                "evidence_hit_ids": list(i.evidence_hit_ids)[:10],
                "review_status": s.review_status.value,
            }
            for s in items[: a.limit]
            for i in [s.incident]
        ]
        evidence = self._evidence.mission_evidence(mission_id)
        analysed = evidence.analysis is not None
        notes = [
            *evidence.limitations,  # provenance: simulated source, text-based perception, site time
            "Incident levels come from AEGIS's deterministic security rules, not from a language model."
            if analysed
            else "The mission has not been analysed: no incidents exist yet. This is not "
            "evidence that nothing happened.",
        ]
        snippets = {
            r["incident_id"]: _incident_snippet(
                r["incident_id"], r["level"], r["location"], r["title"], r["opened_at"], r["auto_status"]
            )
            for r in rows
        }
        return {
            "analysed": analysed,
            "total_matches": len(items),
            "returned": len(rows),
            "incidents": rows,
            "limitations": notes,
            "_snippets": snippets,
        }

    # ---------------------------------------------------------- 8. get_incident_details
    def _incident_details(self, mission_id: str, a: IncidentIdArgs) -> dict[str, Any]:
        d = self._evidence.incident_dossier(a.incident_id, max_frames=MAX_DOSSIER_FRAMES)
        self._own(mission_id, d.incident.mission_id, f"Incident {a.incident_id}")
        i = d.incident
        frames = [_frame_record(f) for f in d.frames]
        hits: list[dict[str, Any]] = [
            {
                "hit_id": h.hit_id,
                "frame_id": h.frame_id,
                "timestamp": _iso(h.timestamp),
                "rule_id": h.rule_id,
                "rule": h.rule_name,
                "level": h.level.name,
                "title": h.title,
                "reason": _clip(h.reason, 200),
            }
            for h in d.hits
        ]
        snippets = {
            i.incident_id: _incident_snippet(
                i.incident_id, i.level.name, i.location, i.title, _iso(i.opened_at), i.auto_status.value
            )
        }
        for h in hits:
            snippets[h["hit_id"]] = _hit_snippet({**h, "incident_id": i.incident_id})
        for f, record in zip(frames, d.frames, strict=True):
            snippets[f["frame_id"]] = EvidenceSnippet(
                f["frame_id"], "FRAME", f["timestamp"], f"{f['location']}: {f['description']}"
            )
            snippets.update(_frame_telemetry_snippets(record))
        return {
            "incident": {
                "incident_id": i.incident_id,
                "level": i.level.name,
                "title": i.title,
                "location": i.location,
                "reason": i.reason,
                "recommendation": i.recommendation,
                "opened_at": _iso(i.opened_at),
                "last_seen": _iso(i.last_seen),
                "auto_status": i.auto_status.value,
                "closed_at": _iso(i.closed_at),
                "rule_ids": list(i.rule_ids),
            },
            "rule_hits": hits,
            "basis": [
                {
                    "hit_id": b.hit_id,
                    "kind": b.kind.value,
                    "evidence_id": b.evidence_id,
                    "facts": dict(b.facts),
                }
                for b in d.basis
            ],
            "frames": frames,
            "notifications": [
                {
                    "notification_id": n.notification_id,
                    "kind": n.kind.value,
                    "level": n.level.name,
                    "timestamp": _iso(n.timestamp),
                    "hit_id": n.hit_id,
                }
                for n in d.notifications
            ],
            "review": {
                "status": d.review.review.status.value,
                "assignee": d.review.review.assignee,
                "notes": len(d.review.notes),
            },
            "truncated": d.truncated,
            "provenance": _provenance(d.provenance),
            "limitations": list(d.limitations),
            "_snippets": snippets,
        }

    # ---------------------------------------------------------- 9. get_mission_summary
    def _mission_summary(self, mission_id: str, a: NoArgs) -> dict[str, Any]:
        details = self._mission_details(mission_id, NoArgs())
        incidents = self._search_incidents(mission_id, SearchIncidentsArgs(limit=MAX_SEARCH_RESULTS))
        by_level: dict[str, int] = {}
        for row in incidents["incidents"]:
            by_level[row["level"]] = by_level.get(row["level"], 0) + 1
        snippets = {**details.pop("_snippets"), **incidents.pop("_snippets")}
        return {
            **details,
            "incident_count": incidents["total_matches"],
            "incidents_by_level": by_level,
            "incidents": [
                {
                    k: r[k]
                    for k in (
                        "incident_id",
                        "level",
                        "title",
                        "location",
                        "opened_at",
                        "auto_status",
                        "evidence_hit_ids",
                    )
                }
                for r in incidents["incidents"]
            ],
            "limitations": [*details["limitations"], *incidents["limitations"]],
            "_snippets": snippets,
        }


TOOLS: dict[str, _Tool] = {
    t.name: t
    for t in (
        _Tool(
            "search_frames",
            "Search the mission's video frames by words in their text descriptions, location "
            "and/or time window. Returns up to 10 frames with timestamps, locations and matched telemetry.",
            SearchFramesArgs,
            lambda s, m, a: s._search_frames(m, a),
        ),
        _Tool(
            "get_frame_details",
            "Everything stored about one frame: description, detections read from its text, "
            "matched telemetry, rule hits and their basis, incidents and notifications.",
            FrameIdArgs,
            lambda s, m, a: s._frame_details(m, a),
        ),
        _Tool(
            "get_mission_details",
            "The mission's metadata: drone, status, start/end times, frame and telemetry "
            "counts, correlation quality and whether it has been analysed.",
            NoArgs,
            lambda s, m, a: s._mission_details(m, a),
        ),
        _Tool(
            "search_telemetry",
            "Drone telemetry records (battery, altitude, position, location) in a time window "
            "or around one time. Up to 10 records.",
            SearchTelemetryArgs,
            lambda s, m, a: s._search_telemetry(m, a),
        ),
        _Tool(
            "get_mission_timeline",
            "The mission's events in causal order (frames, detections, rule hits, "
            "incidents opened/closed, notifications, review actions), optionally filtered by kind and time.",
            TimelineArgs,
            lambda s, m, a: s._timeline(m, a),
        ),
        _Tool(
            "get_correlated_evidence",
            "Resolve any evidence ID to its stored record and the IDs linked to it "
            "(for a frame: its matched telemetry).",
            EvidenceIdArgs,
            lambda s, m, a: s._correlated(m, a),
        ),
        _Tool(
            "search_incidents",
            "The mission's stored incidents, most severe first, optionally filtered by "
            "minimum level, OPEN/CLOSED status and location.",
            SearchIncidentsArgs,
            lambda s, m, a: s._search_incidents(m, a),
        ),
        _Tool(
            "get_incident_details",
            "One incident's full evidence: rule hits, the facts each rule used, frames "
            "with detections and telemetry, notifications and review status.",
            IncidentIdArgs,
            lambda s, m, a: s._incident_details(m, a),
        ),
        _Tool(
            "get_mission_summary",
            "Overview of the mission: details, analysis counts and its incidents by severity.",
            NoArgs,
            lambda s, m, a: s._mission_summary(m, a),
        ),
    )
}

TOOL_NAMES: tuple[str, ...] = tuple(TOOLS)


def evidence_ids_in(results: Iterable[ToolResult]) -> set[str]:
    return {i for r in results if r.ok for i in r.evidence_ids}
