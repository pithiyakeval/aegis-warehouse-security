"""SQLite event memory: implements ``ObservationRepository``.

Indexes EVERY frame (quiet ones too) with a timestamp so it can be queried by
time, place or object, and remembers earlier sightings so the domain policies in
``aegis.domain.sightings`` can decide visits and dwell time. Frames are expected
to arrive in time order, like a live stream.

Concurrency: Streamlit runs each user action on a different thread, so the
connection is opened with ``check_same_thread=False``. A re-entrant lock
serialises every use of the shared connection, which keeps it safe if one
repository is ever shared between threads (e.g. by a future API worker).
"""
from __future__ import annotations

import sqlite3
import threading
from datetime import datetime, timedelta
from typing import Any

from aegis.domain.observations import ParsedObservation
from aegis.domain.sightings import PriorSighting, Sighting, decide_presence_start, decide_visit, entity_key
from aegis.infrastructure.database.sqlite.schema import initialise

Row = dict[str, Any]


def _iso(dt: datetime) -> str:
    return dt.isoformat(timespec="seconds")


class SQLiteObservationRepository:
    def __init__(self, path: str = ":memory:", visit_gap_minutes: int = 30) -> None:
        self._lock = threading.RLock()
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        initialise(self.db)
        self.visit_gap = timedelta(minutes=visit_gap_minutes)

    # ------------------------------------------------------------------ write
    def save(self, parsed: ParsedObservation) -> list[Sighting]:
        """Index the frame, remember its detections, return what memory knows."""
        return self.save_frame(parsed)[1]

    def save_frame(self, parsed: ParsedObservation) -> tuple[int, list[Sighting]]:
        """Like save(), but also returns the new frame's id (the evidence reference).

        The frame and all its detections are written in one transaction.
        """
        with self._lock, self.db:
            return self._save_frame(parsed)

    def _save_frame(self, parsed: ParsedObservation) -> tuple[int, list[Sighting]]:
        ts = parsed.timestamp
        day = ts.date().isoformat()
        cur = self.db.execute(
            "INSERT INTO frames(ts, day, location, altitude_m, battery_pct, raw_text, reader)"
            " VALUES (?,?,?,?,?,?,?)",
            (_iso(ts), day, parsed.location, parsed.altitude_m,
             parsed.battery_pct, parsed.raw_text, parsed.reader),
        )
        frame_id = cur.lastrowid
        assert frame_id is not None

        sightings: list[Sighting] = []
        for d in parsed.detections:
            key = entity_key(d)
            previous_today = self._previous_today(key, day, ts)
            visit = decide_visit(ts, previous_today, self._highest_visit(key, day),
                                 self.visit_gap)
            presence_start = decide_presence_start(
                ts, self._previous_here(key, parsed.location, ts), self.visit_gap)

            self.db.execute(
                "INSERT INTO detections(frame_id, ts, day, location, object_type, label,"
                " colour, activity, unidentified, entity_key, visit_no, visit_start,"
                " presence_start)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (frame_id, _iso(ts), day, parsed.location, d.object_type, d.label,
                 d.colour, d.activity, int(d.unidentified), key, visit.visit_no,
                 _iso(visit.visit_start), _iso(presence_start)),
            )
            sightings.append(Sighting(
                detection=d, timestamp=ts, location=parsed.location,
                frame_id=frame_id, visit_no=visit.visit_no, is_new_visit=visit.is_new_visit,
                visit_start=visit.visit_start,
                dwell_minutes=(ts - presence_start).total_seconds() / 60,
                previously_seen=previous_today.timestamp if previous_today else None,
                presence_start=presence_start,
            ))
        return frame_id, sightings

    def _previous_today(self, key: str, day: str, ts: datetime) -> PriorSighting | None:
        row = self.db.execute(
            "SELECT ts, visit_no, visit_start FROM detections"
            " WHERE entity_key=? AND day=? AND ts<=?"
            " ORDER BY ts DESC, id DESC LIMIT 1",
            (key, day, _iso(ts)),
        ).fetchone()
        if row is None:
            return None
        return PriorSighting(datetime.fromisoformat(row["ts"]), row["visit_no"],
                             datetime.fromisoformat(row["visit_start"]))

    def _highest_visit(self, key: str, day: str) -> int:
        row = self.db.execute(
            "SELECT COALESCE(MAX(visit_no), 0) FROM detections WHERE entity_key=? AND day=?",
            (key, day)).fetchone()
        return int(row[0])

    def _previous_here(self, key: str, location: str,
                       ts: datetime) -> tuple[datetime, datetime] | None:
        """(last seen at this location, its presence start), any day."""
        row = self.db.execute(
            "SELECT ts, COALESCE(presence_start, visit_start) AS start FROM detections"
            " WHERE entity_key=? AND location=? AND ts<=?"
            " ORDER BY ts DESC, id DESC LIMIT 1",
            (key, location, _iso(ts)),
        ).fetchone()
        if row is None:
            return None
        return datetime.fromisoformat(row["ts"]), datetime.fromisoformat(row["start"])

    # ------------------------------------------------------------------ read
    def search(self, object_type: str | None = None, label: str | None = None,
               location: str | None = None, start: datetime | None = None,
               end: datetime | None = None) -> list[Row]:
        """Detections, filtered by object, place and/or time range. Oldest first.

        'show all truck events'   -> search(label="truck")
        'everything at Gate A'    -> search(location="Gate A")
        'between midnight and 2'  -> search(start=..., end=...)
        """
        sql, args = "SELECT * FROM detections WHERE 1=1", []
        if object_type:
            sql += " AND object_type=?"
            args.append(object_type)
        if label:
            sql += " AND label=?"
            args.append(label)
        if location:
            sql += " AND location=?"
            args.append(location)
        if start:
            sql += " AND ts>=?"
            args.append(_iso(start))
        if end:
            sql += " AND ts<=?"
            args.append(_iso(end))
        sql += " ORDER BY ts, id"
        with self._lock:
            return [dict(r) for r in self.db.execute(sql, args)]

    def frames(self, start: datetime | None = None, end: datetime | None = None) -> list[Row]:
        """EVERY indexed frame (quiet ones too) in a time range."""
        sql, args = "SELECT * FROM frames WHERE 1=1", []
        if start:
            sql += " AND ts>=?"
            args.append(_iso(start))
        if end:
            sql += " AND ts<=?"
            args.append(_iso(end))
        sql += " ORDER BY ts, id"
        with self._lock:
            return [dict(r) for r in self.db.execute(sql, args)]

    def object_summary(self) -> dict[str, int]:
        """'What objects were in the video?' -> {'truck': 2, 'person': 4, ...}"""
        with self._lock:
            rows = self.db.execute(
                "SELECT label, COUNT(*) AS n FROM detections GROUP BY label ORDER BY n DESC")
            return {r["label"]: r["n"] for r in rows}

    def close(self) -> None:
        with self._lock:
            self.db.close()
