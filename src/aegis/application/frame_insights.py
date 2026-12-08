"""Frame explorer queries: filter stored video frames by mission, time, place, text AND object.

Stored frames carry a TEXT description (simulated perception). Their "detections"
here are read from that text by a ``TextDetector`` (the keyword reader) at query
time: they are not computer vision, not confidence-scored and not stored. Callers
must present them that way.

Object filtering cannot be done in the database (detections of video frames are
not stored yet), so it scans matching frames page by page, up to ``MAX_OBJECT_SCAN``
frames. If that limit is reached the result says so (``scan_limited``) rather than
pretending the count is complete.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from aegis.application.ports import TextDetector
from aegis.application.video_queries import FrameView, MissionQueries
from aegis.core.pagination import MAX_PAGE_SIZE, Page
from aegis.domain.observations import Detection
from aegis.domain.video import VideoFrame

MAX_OBJECT_SCAN = 10_000
OBJECT_TYPES = ("person", "vehicle", "animal", "smoke", "fire")


@dataclass(frozen=True)
class FrameFilter:
    mission_id: str | None = None
    start: datetime | None = None
    end: datetime | None = None
    location_id: str | None = None
    text: str | None = None
    object_type: str | None = None


@dataclass(frozen=True)
class FrameSearch:
    items: tuple[FrameView, ...]
    total: int                 # matches found (all of them unless scan_limited)
    limit: int
    scan_limited: bool = False  # object scan stopped at MAX_OBJECT_SCAN frames

    @property
    def has_more(self) -> bool:
        return len(self.items) < self.total


class FrameInsights:
    def __init__(self, queries: MissionQueries, detector: TextDetector) -> None:
        self._queries = queries
        self._detector = detector

    def detections(self, frame: VideoFrame) -> list[Detection]:
        """Detections read from the frame's description text (not computer vision)."""
        return self._detector(frame.description)

    def find(self, f: FrameFilter, limit: int = 200) -> FrameSearch:
        if not 1 <= limit <= MAX_PAGE_SIZE:
            raise ValueError(f"limit must be between 1 and {MAX_PAGE_SIZE}, got {limit}")
        if f.object_type is not None and f.object_type not in OBJECT_TYPES:
            raise ValueError(f"unknown object type {f.object_type!r}")
        text = (f.text or "").strip() or None

        def page_at(size: int, offset: int) -> Page[FrameView]:
            return self._queries.search_frames(mission_id=f.mission_id, start=f.start, end=f.end,
                                               location_id=f.location_id, text=text,
                                               limit=size, offset=offset)

        if f.object_type is None:
            page = page_at(limit, 0)
            return FrameSearch(page.items, page.total, limit)

        matches: list[FrameView] = []
        total, scanned, offset = 0, 0, 0
        while scanned < MAX_OBJECT_SCAN:
            page = page_at(MAX_PAGE_SIZE, offset)
            for view in page.items:
                scanned += 1
                if any(d.object_type == f.object_type for d in self.detections(view.frame)):
                    total += 1
                    if len(matches) < limit:
                        matches.append(view)
            if not page.has_more:
                return FrameSearch(tuple(matches), total, limit)
            offset += MAX_PAGE_SIZE
        return FrameSearch(tuple(matches), total, limit, scan_limited=True)
