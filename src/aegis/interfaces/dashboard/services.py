"""View-model builders: application results -> tables and rows for the pages.

This module formats data for display. It holds no business rules: severity,
evidence and metrics come from ``aegis.application``.
"""
from __future__ import annotations

import itertools
from collections.abc import Iterable
from datetime import datetime, timedelta
from typing import Any

import pandas as pd

from aegis.application.analytics import frame_severity, severity_of_frame_id
from aegis.application.events import EventRecord
from aegis.application.incidents import incident_evidence, rules_fired
from aegis.application.ingestion import FrameResult, SecurityPipeline
from aegis.application.video_queries import FrameView, MissionSummary, MissionTimeline
from aegis.domain.incidents.entities import Incident
from aegis.domain.incidents.review import AuditEvent, ReviewNote
from aegis.domain.observations import Detection
from aegis.domain.security_rules.entities import RuleHit
from aegis.domain.telemetry import TelemetryRecord
from aegis.interfaces.dashboard.constants import ZONE_NAME
from aegis.interfaces.dashboard.formatting import inc_id, obs_id, ts_seconds, ts_short, utc


def top_level(frame: FrameResult) -> str | None:
    level = frame_severity(frame)
    return level.name if level else None


def frame_level(pipeline: SecurityPipeline, frame_id: int) -> str:
    level = severity_of_frame_id(pipeline, frame_id)
    return level.name if level else "—"


def incident_location(pipeline: SecurityPipeline, incident_id: int) -> str:
    return next((i.location for i in pipeline.incidents.incidents if i.id == incident_id), "")


def filtered_incidents(incidents: list[Incident], loc: str | None, level: str | None,
                       status: str | None) -> list[Incident]:
    out = incidents
    if loc:
        out = [i for i in out if i.location == loc]
    if level:
        out = [i for i in out if i.level.name == level]
    if status:
        out = [i for i in out if i.status == status]
    return sorted(out, key=lambda i: i.opened_at, reverse=True)


def detection_df(pipeline: SecurityPipeline, rows: list[dict[str, Any]]) -> pd.DataFrame:
    return pd.DataFrame([{"Observation ID": obs_id(r["frame_id"]),
                          "Time": datetime.fromisoformat(r["ts"]).strftime("%d %b %H:%M"),
                          "Object": " ".join(w for w in (r["colour"], r["label"]) if w),
                          "Type": r["object_type"], "Activity": r["activity"] or "—",
                          "Location": r["location"], "Unidentified": "Yes" if r["unidentified"] else "No",
                          "Visit today": r["visit_no"], "Alert": frame_level(pipeline, r["frame_id"])}
                         for r in rows])


def table_for(pipeline: SecurityPipeline, view: str, loc: str | None = None,
              level: str | None = None) -> pd.DataFrame:
    """The Command Center focus table for a view, filtered by location and level."""
    rows: list[dict[str, Any]] = []
    if view == "frames":
        for f in pipeline.frames:
            p = f.parsed
            seen = ", ".join(d.name for d in p.detections)
            rows.append({"Observation ID": obs_id(f.frame_id) if f.frame_id is not None else "—",
                         "Time": p.timestamp.strftime("%d %b %H:%M"), "Location": p.location,
                         "Battery": p.battery_pct, "Altitude (m)": p.altitude_m,
                         "Camera observation": p.raw_text, "Brain read": seen or "nothing unusual",
                         "Alert": top_level(f) or "—"})
    elif view == "detections":
        rows = detection_df(pipeline, pipeline.observations.search()).to_dict("records")
    elif view == "hits":
        for f in pipeline.frames:
            for h in f.hits:
                rows.append({"Observation ID": obs_id(h.frame_id) if h.frame_id is not None else "—",
                             "Time": h.timestamp.strftime("%d %b %H:%M"), "Level": h.level.name,
                             "Rule": f"#{h.rule_id} {h.rule_name}", "Location": h.location,
                             "Reason": h.reason, "Recommended action": h.recommendation})
    elif view == "notifications":
        for f in pipeline.frames:
            for n in f.notifications:
                rows.append({"Time": n.timestamp.strftime("%d %b %H:%M"), "Type": n.kind,
                             "Level": n.level.name, "Incident": inc_id(n.incident_id),
                             "Observation ID": obs_id(n.frame_id) if n.frame_id is not None else "—",
                             "Location": incident_location(pipeline, n.incident_id),
                             "Message": n.title, "Recommended action": n.recommendation})
    df = pd.DataFrame(rows)
    if df.empty:
        return df
    if loc:
        df = df[df["Location"] == loc]
    if level:
        severity_column = "Level" if "Level" in df.columns else ("Alert" if "Alert" in df.columns else None)
        if severity_column:
            df = df[df[severity_column] == level]
    return df.reset_index(drop=True)


def incidents_export(incidents: list[Incident]) -> pd.DataFrame:
    return pd.DataFrame([{"id": i.id, "level": i.level.name, "status": i.status, "location": i.location,
                          "opened": i.opened_at.isoformat(), "title": i.title, "reason": i.reason,
                          "recommendation": i.recommendation} for i in incidents])


def evidence_table(pipeline: SecurityPipeline, incident: Incident) -> tuple[pd.DataFrame, dict[int, str]]:
    """The recorded evidence frames of an incident, and the names of the rules that fired."""
    items = incident_evidence(pipeline, incident)
    rows = [{"Observation ID": f"OBS-{e.frame_id}",
             "Time": e.timestamp.strftime("%d %b %H:%M"), "Drone at": e.location,
             "Camera observation": e.raw_text,
             "Rules fired": ", ".join(f"#{h.rule_id} {h.rule_name}" for h in e.hits),
             "Level": e.level.name} for e in items]
    return pd.DataFrame(rows), rules_fired(items)


def event_rows(pipeline: SecurityPipeline) -> pd.DataFrame:
    """One row per processed observation (the live-operations stream)."""
    rows = []
    for f in pipeline.frames:
        p = f.parsed
        rows.append({
            "Timestamp": p.timestamp, "Time": p.timestamp.strftime("%d %b %H:%M:%S"),
            "Location": p.location, "Zone": ZONE_NAME.get(p.location, ""),
            "Alert": top_level(f) or "Normal", "Battery": p.battery_pct,
            "Altitude (m)": p.altitude_m, "Observation": p.raw_text,
            "Detections": ", ".join(d.name for d in p.detections) or "—",
            "Notifications": len(f.notifications),
        })
    return pd.DataFrame(rows)


def execution_trace(pipeline: SecurityPipeline) -> pd.DataFrame:
    """Pipeline stages per processed frame, newest first."""
    trace = []
    for f in pipeline.frames:
        parsed = f.parsed
        when = parsed.timestamp.strftime("%d %b %H:%M:%S")
        trace.append({"Time": when, "Evidence": obs_id(f.frame_id) if f.frame_id is not None else "—",
                      "Stage": "01 · Observation intake",
                      "Result": f"Observation received at {parsed.location}", "Status": "Processed"})
        trace.append({"Time": when, "Evidence": obs_id(f.frame_id) if f.frame_id is not None else "—",
                      "Stage": "02 · Keyword reader",
                      "Result": f"{len(parsed.detections)} detection(s) parsed", "Status": "Processed"})
        trace.append({"Time": when, "Evidence": obs_id(f.frame_id) if f.frame_id is not None else "—",
                      "Stage": "03 · Rules engine", "Result": f"{len(f.hits)} rule hit(s)",
                      "Status": "Alert" if f.hits else "No alert"})
        if f.notifications:
            trace.append({"Time": when, "Evidence": obs_id(f.frame_id) if f.frame_id is not None else "—",
                          "Stage": "04 · Notification",
                          "Result": f"{len(f.notifications)} notification(s) emitted", "Status": "Emitted"})
    return pd.DataFrame(trace[::-1])


# ---------------------------------------------------------------- video intelligence
def _num(value: float | None, digits: int = 1) -> float | None:
    return None if value is None else round(value, digits)


def frame_rows(views: Iterable[FrameView], objects: dict[str, str] | None = None) -> pd.DataFrame:
    """One row per stored frame with its stored telemetry correlation.

    `objects` (frame id -> text-derived object names) adds an "Objects (from text)" column.
    """
    rows = []
    for v in views:
        f, link, t = v.frame, v.link, v.telemetry
        c = link.correlation if link else None
        rows.append({
            "Time": f.timestamp.strftime("%d %b %H:%M:%S"), "Frame ID": f.frame_id, "Frame #": f.frame_number,
            "Location": f.location_id or "not reported", "Description": f.description,
            "Telemetry": c.telemetry_id if c and c.telemetry_id else "—",
            "Match": c.quality.value if c else "NOT CORRELATED",
            "Offset (s)": _num(c.offset_seconds) if c else None,
            "Location conflict": "Yes" if c and c.location_conflict else "No",
            "Battery %": _num(t.battery_pct) if t else None,
            "Altitude (m)": _num(t.altitude_m) if t else None,
            **({"Objects (from text)": objects.get(f.frame_id, "—")} if objects is not None else {}),
        })
    return pd.DataFrame(rows)


def timeline_rows(timeline: MissionTimeline) -> pd.DataFrame:
    rows = []
    for e in timeline.entries:
        if e.frame is not None:
            row = frame_rows([e.frame]).iloc[0].to_dict()
        else:
            row = {"Time": e.timestamp.strftime("%d %b %H:%M:%S"), "Description": e.summary}
        rows.append({"Event": e.kind.value.replace("_", " ").title(), **row})
    return pd.DataFrame(rows)


def telemetry_rows(records: Iterable[TelemetryRecord]) -> pd.DataFrame:
    return pd.DataFrame([{
        "Timestamp": r.timestamp, "Time": r.timestamp.strftime("%H:%M:%S"), "Telemetry ID": r.telemetry_id,
        "Zone": r.location_id or "not reported", "Latitude": r.latitude, "Longitude": r.longitude,
        "Altitude (m)": r.altitude_m, "Heading (°)": r.heading_deg, "Speed (m/s)": r.speed_mps,
        "Battery %": r.battery_pct, "Missing": ", ".join(r.missing_fields) or "—",
    } for r in records])


def telemetry_gaps(records: list[TelemetryRecord], expected: timedelta) -> pd.DataFrame:
    """Stretches with no telemetry longer than twice the expected interval."""
    gaps = [{"From": a.timestamp.strftime("%H:%M:%S"), "To": b.timestamp.strftime("%H:%M:%S"),
             "No telemetry for": f"{(b.timestamp - a.timestamp).total_seconds():.0f} s"}
            for a, b in itertools.pairwise(records) if b.timestamp - a.timestamp > 2 * expected]
    return pd.DataFrame(gaps)


# ---------------------------------------------------------------- events
def events_df(records: Iterable[EventRecord]) -> pd.DataFrame:
    return pd.DataFrame([{
        "Observation ID": r.observation_id, "Time": ts_seconds(r.timestamp), "Location": r.location,
        "Type": r.kind.value, "Alert": r.level.name if r.level else "—",
        "Detections": ", ".join(d.name for d in r.detections) or "—", "Rule hits": r.rule_hits,
        "Notifications": r.notifications, "Incidents": ", ".join(inc_id(i) for i in r.incident_ids) or "—",
        "Camera observation": r.raw_text,
    } for r in records])


def detections_table(detections: Iterable[Detection]) -> pd.DataFrame:
    return pd.DataFrame([{"Object": d.name, "Type": d.object_type, "Activity": d.activity or "—",
                          "Unidentified": "Yes" if d.unidentified else "No"} for d in detections])


def hits_table(hits: Iterable[RuleHit]) -> pd.DataFrame:
    return pd.DataFrame([{"Rule": f"#{h.rule_id} {h.rule_name}", "Level": h.level.name, "Location": h.location,
                          "Reason": h.reason, "Recommended action": h.recommendation} for h in hits])


# ---------------------------------------------------------------- incident review
def audit_rows(events: Iterable[AuditEvent]) -> pd.DataFrame:
    return pd.DataFrame([{"When (UTC)": utc(e.created_at), "Action": e.action.value.replace("_", " ").title(),
                          "By (self-declared)": e.actor, "Detail": e.detail} for e in events])


def note_rows(notes: Iterable[ReviewNote]) -> pd.DataFrame:
    return pd.DataFrame([{"When (UTC)": utc(n.created_at), "Author (self-declared)": n.author, "Note": n.text}
                         for n in notes])


# ---------------------------------------------------------------- missions
def mission_rows(summaries: Iterable[MissionSummary]) -> pd.DataFrame:
    rows = []
    for s in summaries:
        m, c = s.mission, s.correlation_counts
        rows.append({
            "Mission": m.mission_id, "Name": m.mission_name, "Status": m.status.value,
            "Origin": "SIMULATED" if m.simulated else "Recorded", "Drone": m.drone_id,
            "Started": ts_short(m.started_at), "Ended": ts_short(m.ended_at),
            "Duration (min)": round(m.duration.total_seconds() / 60, 1) if m.duration else None,
            "Frames": m.frame_count, "Telemetry": s.telemetry_count,
            **{f"{q.value.title()} match": n for q, n in c.items()},
            "Not correlated": m.frame_count - s.correlated_frames,
        })
    return pd.DataFrame(rows)
