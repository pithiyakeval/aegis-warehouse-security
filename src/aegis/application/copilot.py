"""Copilot use case: answers operators' questions from event memory + incidents.

This version is deterministic (keywords + the searchable index), so it is fast,
free and testable. An LLM can later sit on top for fuzzier questions, with this
module as the fallback.

"Yesterday" and "today" are relative to the LATEST frame the pipeline has seen.

``answer_question`` also returns the evidence behind every answer: row IDs
(``OBS-n`` observations, ``INC-n`` incidents, mission and video-frame IDs) and the
limitations that apply. With a mission store it can answer questions about stored
missions and video frames.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from typing import Any

from aegis.application.frame_insights import FrameFilter, FrameInsights
from aegis.application.ingestion import SecurityPipeline
from aegis.application.video_queries import MissionQueries
from aegis.domain.incidents.entities import Incident
from aegis.domain.observations import OBJECT_LABELS
from aegis.domain.security_rules.entities import Level

# words that mean a whole CATEGORY (search by object_type)
TYPE_WORDS = {"vehicle": "vehicle", "person": "person", "people": "person",
              "animal": "animal", "smoke": "smoke", "fire": "fire"}

EXAMPLES = [
    "What objects were in the video?",
    "Show all vehicles that entered yesterday",
    "Was there any suspicious activity near Gate A?",
    "What happened between midnight and 2 AM?",
    "How many times did the blue truck come?",
]

HELP = ("I can answer questions about what the drone saw. Try asking:\n"
        + "\n".join(f"- {e}" for e in EXAMPLES))


# ----------------------------------------------------------------- parsing
def _find_location(q: str) -> str | None:
    m = re.search(r"\b(gate|zone)\s*([a-d])\b", q.lower())
    return f"{m.group(1).capitalize()} {m.group(2).upper()}" if m else None


def _find_object(q: str) -> tuple[str | None, str | None]:
    """-> (object_type, label). 'vehicles' -> type; 'truck' -> label."""
    for tok in re.findall(r"[a-z]+", q.lower()):
        for t in (tok, tok[:-1] if tok.endswith("s") else tok):
            if t in TYPE_WORDS:
                return TYPE_WORDS[t], None
            if t in OBJECT_LABELS:
                return None, t
    return None, None


def _parse_clock(s: str) -> time | None:
    s = s.strip().lower()
    if s == "midnight":
        return time(0, 0)
    if s == "noon":
        return time(12, 0)
    m = re.fullmatch(r"(\d{1,2})(?::(\d{2}))?\s*(am|pm)?", s)
    if not m:
        return None
    h, mi, ap = int(m.group(1)), int(m.group(2) or 0), m.group(3)
    if ap == "pm" and h < 12:
        h += 12
    if ap == "am" and h == 12:
        h = 0
    return time(h, mi) if h <= 23 and mi <= 59 else None


def _find_time_range(q: str) -> tuple[time, time] | None:
    m = re.search(r"(?:between|from)\s+(.+?)\s+(?:and|to)\s+(.+?)\s*(?:\?|\.|$)", q.lower())
    if not m:
        return None
    a, b = _parse_clock(m.group(1)), _parse_clock(m.group(2))
    return (a, b) if a and b else None


def _in_range(ts: datetime, rng: tuple[time, time]) -> bool:
    start, end = rng
    t = ts.time()
    return start <= t <= end if start <= end else (t >= start or t <= end)   # wraps midnight


def _latest(pipeline: SecurityPipeline) -> datetime:
    return pipeline.frames[-1].parsed.timestamp


def _find_day(q: str, pipeline: SecurityPipeline) -> date | None:
    ref = _latest(pipeline).date()
    ql = q.lower()
    if "yesterday" in ql:
        return ref - timedelta(days=1)
    if "today" in ql:
        return ref
    return None


# ----------------------------------------------------------------- formatting
def _group(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Merge consecutive frames of one visit into one readable event."""
    groups: dict[tuple[Any, ...], dict[str, Any]] = {}
    for r in rows:
        key = (r["entity_key"], r["day"], r["visit_no"], r["location"])
        ts = datetime.fromisoformat(r["ts"])
        g = groups.setdefault(key, {"first": ts, "last": ts, "n": 0, "label": r["label"],
                                    "colour": r["colour"], "location": r["location"],
                                    "unidentified": bool(r["unidentified"]), "frames": []})
        g["last"], g["n"] = ts, g["n"] + 1
        if r.get("frame_id") is not None and r["frame_id"] not in g["frames"]:
            g["frames"].append(r["frame_id"])
    return sorted(groups.values(), key=lambda g: g["first"])


def _event_line(g: dict[str, Any]) -> str:
    name = " ".join(w for w in (g["colour"], g["label"]) if w)
    if g["unidentified"]:
        name = f"unidentified {name}"
    name = name[0].upper() + name[1:]
    when = f"{g['first']:%d %b %H:%M}"
    if g["last"] != g["first"]:
        when += f"–{g['last']:%H:%M} ({g['n']} frames)"
    return f"- {name} at {g['location']}, {when}"


def _incident_lines(incs: list[Incident]) -> list[str]:
    out = []
    for i in sorted(incs, key=lambda i: i.opened_at):
        out.append(f"- **{i.level.name}**: {i.title}. Recommended: {i.recommendation}")
    return out


# ----------------------------------------------------------------- answers
def summarize(pipeline: SecurityPipeline) -> str:
    """One-sentence summary of everything the drone saw."""
    if not pipeline.frames:
        return "The drone has not sent any frames yet."
    a, b = pipeline.frames[0].parsed.timestamp, _latest(pipeline)
    incs = pipeline.incidents.incidents
    head = f"Between {a:%d %b %H:%M} and {b:%d %b %H:%M} the drone logged {len(pipeline.frames)} frames"
    if not incs:
        return head + " and nothing needed attention."
    crit = [i for i in incs if i.level == Level.CRITICAL]
    text = f"{head} and raised {len(incs)} incident{'s' if len(incs) != 1 else ''}"
    if crit:
        text += f", including {len(crit)} critical: " + " and ".join(
            i.title[0].lower() + i.title[1:] for i in crit)
    return text + "."


def answer(question: str, pipeline: SecurityPipeline) -> str:
    q = question.strip()
    ql = q.lower()
    if not pipeline.frames:
        return ("The brain has not processed any frames yet. Load the scripted day or send an "
                "observation from the sidebar.")
    if not q:
        return HELP

    mem = pipeline.observations
    location = _find_location(q)
    otype, label = _find_object(q)
    day = _find_day(q, pipeline)
    rng = _find_time_range(q)
    start = datetime.combine(day, time.min) if day else None
    end = datetime.combine(day, time.max) if day else None

    def detections() -> list[dict[str, Any]]:
        rows = mem.search(object_type=otype, label=label, location=location, start=start, end=end)
        return [r for r in rows if rng is None or _in_range(datetime.fromisoformat(r["ts"]), rng)]

    # 1. summary
    if re.search(r"summar|overview|recap", ql):
        return summarize(pipeline)

    # 2. what objects were seen
    if re.search(r"what (objects|things)|which objects|what did you see|what was in|objects were", ql):
        counts = mem.object_summary()
        parts = ", ".join(f"{n} × {label}" for label, n in counts.items())
        visits = _group(mem.search())
        return (f"Objects the drone saw: {parts} (as individual detections). "
                f"That is {len(visits)} separate event(s) across {len(pipeline.frames)} frames.")

    # 3. battery
    if "battery" in ql:
        last = pipeline.frames[-1].parsed
        low = [i for i in pipeline.incidents.incidents if i.key == "drone_battery"]
        extra = f" A low-battery incident was raised at {low[0].opened_at:%H:%M}." if low else ""
        return f"The drone's battery is {last.battery_pct}% (as of {last.timestamp:%d %b %H:%M}).{extra}"

    # 4. counting visits
    if (otype or label) and re.search(r"how many|how often|how much|count|times", ql):
        events = _group(detections())
        name = label or otype
        if not events:
            return f"I have no record of any {name} in that period."
        times = ", ".join(f"{g['first']:%d %b %H:%M}" for g in events)
        return f"The {name} was seen on {len(events)} separate visit(s): {times}."

    # 5. a time window -> everything that happened in it
    if rng:
        events = _group(detections())
        incs = [i for i in pipeline.incidents.search(location=location)
                if _in_range(i.opened_at, rng)]
        if not events and not incs:
            return "Nothing was recorded in that time window."
        text = "\n".join(_event_line(g) for g in events)
        if incs:
            text += "\n\n**Alerts raised:**\n" + "\n".join(_incident_lines(incs))
        return text

    # 6. suspicious / alerts / incidents
    if re.search(r"suspicious|alert|incident|critical|emergency|danger|unusual|wrong|threat|problem", ql):
        incs = pipeline.incidents.search(location=location, start=start, end=end)
        if not incs:
            where = f" near {location}" if location else ""
            return f"No incidents were raised{where} in that period."
        where = f" near {location}" if location else ""
        return f"{len(incs)} incident(s){where}:\n" + "\n".join(_incident_lines(incs))

    # 7. show events for an object and/or place
    if otype or label or location:
        events = _group(detections())
        if not events:
            return "I have no record of that."
        return f"{len(events)} event(s):\n" + "\n".join(_event_line(g) for g in events)

    return HELP


# ------------------------------------------------- answer + evidence table
NO_LLM = "Deterministic keyword retrieval over stored records: no language model is configured."


@dataclass
class AnswerResult:
    """What the dashboard shows: the answer, the rows behind it, their IDs and the limitations."""
    question: str
    answer: str
    rows: list[dict[str, Any]] = field(default_factory=list)
    evidence_ids: list[str] = field(default_factory=list)
    limitations: list[str] = field(default_factory=list)


_INCIDENT_WORDS = r"suspicious|alert|incident|critical|emergency|danger|unusual|wrong|threat|problem"


def _obs_ids(frame_ids: list[int]) -> str:
    return ", ".join(f"OBS-{n}" for n in frame_ids)


def _incident_rows(incs: list[Incident]) -> list[dict[str, Any]]:
    return [{"ID": f"INC-{i.id}", "Level": i.level.name, "Location": i.location,
             "Opened": f"{i.opened_at:%d %b %H:%M}", "Incident": i.title,
             "Evidence": _obs_ids(i.evidence_frame_ids),
             "Recommended action": i.recommendation}
            for i in sorted(incs, key=lambda i: i.opened_at)]


def _event_rows(groups: list[dict[str, Any]]) -> list[dict[str, Any]]:
    rows = []
    for g in groups:
        name = " ".join(w for w in (g["colour"], g["label"]) if w)
        rows.append({"From": f"{g['first']:%d %b %H:%M}", "To": f"{g['last']:%H:%M}",
                     "Object": name, "Location": g["location"], "Frames": g["n"],
                     "Unidentified": "Yes" if g["unidentified"] else "No",
                     "Evidence": _obs_ids(g["frames"])})
    return rows


def _evidence_rows(question: str, pipeline: SecurityPipeline) -> list[dict[str, Any]]:
    """The table that backs the answer, built from the same parsed question."""
    q, ql = question.strip(), question.strip().lower()
    if not q or not pipeline.frames or "battery" in ql:
        return []
    location = _find_location(q)
    otype, label = _find_object(q)
    day = _find_day(q, pipeline)
    rng = _find_time_range(q)
    start = datetime.combine(day, time.min) if day else None
    end = datetime.combine(day, time.max) if day else None

    if re.search(r"summar|overview|recap", ql):
        return _incident_rows(pipeline.incidents.incidents)
    if re.search(_INCIDENT_WORDS, ql) and not rng and not (otype or label):
        return _incident_rows(pipeline.incidents.search(location=location, start=start, end=end))
    if otype or label or location or rng:
        rows = pipeline.observations.search(object_type=otype, label=label, location=location,
                                   start=start, end=end)
        rows = [r for r in rows if rng is None or _in_range(datetime.fromisoformat(r["ts"]), rng)]
        return _event_rows(_group(rows))
    if re.search(r"what (objects|things)|which objects|what did you see|what was in|objects were", ql):
        return _event_rows(_group(pipeline.observations.search()))
    return []


def _ids_of(rows: list[dict[str, Any]]) -> list[str]:
    ids: list[str] = []
    for r in rows:
        for column in ("ID", "Mission", "Frame ID"):
            if r.get(column) and r[column] not in ids:
                ids.append(str(r[column]))
        for part in str(r.get("Evidence") or "").split(", "):
            if part and part not in ids:
                ids.append(part)
    return ids


_MISSION_WORDS = re.compile(r"\bmissions?\b")
_FRAME_WORDS = re.compile(r"\b(video )?frames?\b")


def _mission_answer(q: str, missions: MissionQueries) -> tuple[str, list[dict[str, Any]], list[str]]:
    page = missions.list_missions(limit=50)
    if not page.items:
        return ("No missions are stored in the configured database.", [],
                ["Only missions stored in the configured database are searched."])
    rows = [{"Mission": m.mission_id, "Name": m.mission_name, "Status": m.status.value,
             "Origin": "SIMULATED" if m.simulated else "recorded", "Drone": m.drone_id,
             "Started": f"{m.started_at:%d %b %H:%M}" if m.started_at else "—",
             "Ended": f"{m.ended_at:%d %b %H:%M}" if m.ended_at else "—", "Frames": m.frame_count}
            for m in page.items]
    lines = [f"- {r['Mission']} ({r['Origin']}): {r['Name']}, {r['Status']}, {r['Frames']} frame(s), "
             f"started {r['Started']}" for r in rows]
    limits = []
    if page.has_more:
        limits.append(f"Showing the 50 most recent of {page.total} missions.")
    if any(m.simulated for m in page.items):
        limits.append("SIMULATED missions are generated demo data, not recordings from a real drone.")
    return f"{page.total} stored mission(s):\n" + "\n".join(lines), rows, limits


def _frame_answer(q: str, frames: FrameInsights) -> tuple[str, list[dict[str, Any]], list[str]]:
    otype, label = _find_object(q)
    location = _find_location(q)
    result = frames.find(FrameFilter(location_id=location, object_type=otype, text=label), limit=50)
    limits = ["Video-frame content is a stored TEXT description (simulated perception); object matches "
              "are read from that text by the keyword reader, not by computer vision."]
    if not (otype or label or location):
        limits.append("No object or location was recognised in the question, so every stored frame matches.")
    if result.scan_limited:
        limits.append("The object search stopped at its scan limit; the count may be incomplete.")
    if not result.items:
        return "No stored video frame matches that.", [], limits
    rows = [{"Frame ID": v.frame.frame_id, "Mission": v.frame.mission_id,
             "Time": f"{v.frame.timestamp:%d %b %H:%M:%S}", "Location": v.frame.location_id or "not reported",
             "Description": v.frame.description} for v in result.items]
    shown = "" if not result.has_more else f" (showing the first {len(rows)})"
    lines = [f"- {r['Frame ID']} at {r['Time']}, {r['Location']}" for r in rows[:10]]
    more = "\n- ..." if len(rows) > 10 else ""
    return f"{result.total} stored video frame(s) match{shown}:\n" + "\n".join(lines) + more, rows, limits


def answer_question(pipeline: SecurityPipeline, question: str, missions: MissionQueries | None = None,
                    frames: FrameInsights | None = None) -> AnswerResult:
    """Dashboard entry point: answer, evidence rows, evidence IDs and limitations.

    With `missions` / `frames`, questions about stored missions and video frames are
    answered from the mission store; otherwise from the observation pipeline.
    """
    q, ql = question.strip(), question.strip().lower()
    limits = [NO_LLM]
    if q and missions is not None and _MISSION_WORDS.search(ql):
        text, rows, extra = _mission_answer(q, missions)
        return AnswerResult(q, text, rows, _ids_of(rows), limits + extra)
    if q and frames is not None and _FRAME_WORDS.search(ql):
        text, rows, extra = _frame_answer(q, frames)
        return AnswerResult(q, text, rows, _ids_of(rows), limits + extra)

    text = answer(question, pipeline)
    rows = _evidence_rows(question, pipeline)
    if not pipeline.frames:
        limits.append("No observations have been processed in this session, so nothing could be searched.")
    elif text == HELP:
        limits.append("The question did not match a supported pattern, so nothing was searched.")
    elif not rows and "battery" not in ql:
        limits.append("No supporting records were found: the answer reflects the absence of matching "
                      "records in the current data, not a confirmed all-clear.")
    if pipeline.frames and re.search(r"\b(yesterday|today)\b", ql):
        limits.append(f"'Yesterday' and 'today' are relative to the latest observation "
                      f"({_latest(pipeline):%d %b %Y}), not to the current date.")
    if "battery" in ql and pipeline.frames:
        last = pipeline.frames[-1]
        limits.append("The battery figure is the last value reported in an observation, not live telemetry.")
        return AnswerResult(q, text, rows, [f"OBS-{last.frame_id}"], limits)
    return AnswerResult(q, text, rows, _ids_of(rows), limits)
