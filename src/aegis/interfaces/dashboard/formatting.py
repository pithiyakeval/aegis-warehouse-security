"""One place for how times and IDs are written on screen.

Event times (observations, frames, telemetry, incidents) are naive SITE-LOCAL time,
exactly as stored. Operator actions (review, notes, audit) are system times in UTC
and always carry the "UTC" suffix, so the two are never confused.
"""
from __future__ import annotations

from datetime import UTC, datetime


def ts(value: datetime | None) -> str:
    """Full site-local timestamp: 07 Dec 2026 03:40:00."""
    return f"{value:%d %b %Y %H:%M:%S}" if value else "—"


def ts_short(value: datetime | None) -> str:
    """Compact site-local timestamp for dense tables: 07 Dec 03:40."""
    return f"{value:%d %b %H:%M}" if value else "—"


def ts_seconds(value: datetime | None) -> str:
    """Site-local timestamp with seconds, for frames and telemetry: 08 Dec 00:47:30."""
    return f"{value:%d %b %H:%M:%S}" if value else "—"


def utc(value: datetime | None) -> str:
    """System time in UTC: 08 Dec 2026 06:12:04 UTC."""
    return f"{value.astimezone(UTC):%d %b %Y %H:%M:%S} UTC" if value else "—"


def obs_id(frame_id: int) -> str:
    return f"OBS-{frame_id}"


def inc_id(incident_id: int) -> str:
    return f"INC-{incident_id}"
