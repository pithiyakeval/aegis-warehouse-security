"""Read-side use cases for stored missions: overview, frame search, telemetry, timeline.

Results are read models built from domain objects. A frame's telemetry is the
STORED correlation result (``FrameView.link``); ``None`` means correlation has not
been run for that frame yet, which is shown as such rather than guessed.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from aegis.application.ports import (
    CorrelationRepository,
    MissionRepository,
    TelemetryRepository,
    VideoFrameRepository,
)
from aegis.core.exceptions import MissionNotFoundError
from aegis.core.pagination import DEFAULT_PAGE_SIZE, Page
from aegis.domain.telemetry import CorrelationQuality, FrameTelemetryLink, TelemetryRecord
from aegis.domain.video import MissionStatus, VideoFrame, VideoMission


@dataclass(frozen=True)
class MissionSummary:
    mission: VideoMission
    telemetry_count: int
    correlation_counts: dict[CorrelationQuality, int]

    @property
    def correlated_frames(self) -> int:
        return sum(self.correlation_counts.values())

    @property
    def correlation_up_to_date(self) -> bool:
        """Every stored frame has a stored correlation result."""
        return self.correlated_frames == self.mission.frame_count


@dataclass(frozen=True)
class FrameView:
    frame: VideoFrame
    link: FrameTelemetryLink | None       # None: correlation not run for this frame yet

    @property
    def telemetry(self) -> TelemetryRecord | None:
        return self.link.correlation.telemetry if self.link else None


class TimelineKind(StrEnum):
    MISSION_STARTED = "MISSION_STARTED"
    FRAME = "FRAME"
    MISSION_COMPLETED = "MISSION_COMPLETED"
    MISSION_FAILED = "MISSION_FAILED"


@dataclass(frozen=True)
class TimelineEntry:
    timestamp: datetime
    kind: TimelineKind
    summary: str
    frame: FrameView | None = None


@dataclass(frozen=True)
class MissionTimeline:
    summary: MissionSummary
    entries: tuple[TimelineEntry, ...]
    frames_total: int
    frames_offset: int
    has_more_frames: bool


class MissionQueries:
    def __init__(self, missions: MissionRepository, frames: VideoFrameRepository,
                 telemetry: TelemetryRepository, correlations: CorrelationRepository) -> None:
        self._missions = missions
        self._frames = frames
        self._telemetry = telemetry
        self._correlations = correlations

    def list_missions(self, limit: int = DEFAULT_PAGE_SIZE, offset: int = 0, *,
                      allowed: frozenset[str] | None = None) -> Page[VideoMission]:
        if allowed is not None:
            return self._missions.list_page(limit, offset, allowed=allowed)
        return self._missions.list_page(limit, offset)

    def get_mission(self, mission_id: str) -> MissionSummary | None:
        mission = self._missions.get(mission_id)
        if mission is None:
            return None
        return MissionSummary(mission, self._telemetry.count(mission_id),
                              self._correlations.quality_counts(mission_id))

    def get_frame(self, frame_id: str) -> FrameView | None:
        frame = self._frames.get(frame_id)
        if frame is None:
            return None
        return FrameView(frame, self._correlations.for_frames([frame_id]).get(frame_id))

    def search_frames(self, *, mission_id: str | None = None, start: datetime | None = None,
                      end: datetime | None = None, location_id: str | None = None, text: str | None = None,
                      limit: int = DEFAULT_PAGE_SIZE, offset: int = 0) -> Page[FrameView]:
        """Frames by mission, time range, location and/or description text, in time order.

        MissionNotFoundError if a `mission_id` is given and does not exist.
        """
        if start and end and end < start:
            raise ValueError("the end of the time range is before its start")
        if mission_id is not None:
            self._require(mission_id)
        page = self._frames.search(mission_id=mission_id, start=start, end=end, location_id=location_id,
                                   text=text, limit=limit, offset=offset)
        return Page(self._views(page.items), page.total, page.limit, page.offset)

    def telemetry(self, mission_id: str, start: datetime | None = None, end: datetime | None = None,
                  limit: int = DEFAULT_PAGE_SIZE, offset: int = 0) -> Page[TelemetryRecord]:
        if start and end and end < start:
            raise ValueError("the end of the time range is before its start")
        self._require(mission_id)
        return self._telemetry.page(mission_id, start, end, limit, offset)

    def timeline(self, mission_id: str, limit: int = DEFAULT_PAGE_SIZE, offset: int = 0) -> MissionTimeline:
        """Mission start, its frames (with telemetry) in time order, and how it ended.

        Frames are paginated; the start entry is on the first page and the end
        entry on the last.
        """
        summary = self.get_mission(mission_id)
        if summary is None:
            raise MissionNotFoundError(mission_id)
        mission = summary.mission
        page = self.search_frames(mission_id=mission_id, limit=limit, offset=offset)
        entries: list[TimelineEntry] = []
        if offset == 0 and mission.started_at:
            entries.append(TimelineEntry(mission.started_at, TimelineKind.MISSION_STARTED,
                                         f"Mission started · drone {mission.drone_id}"))
        entries.extend(
            TimelineEntry(v.frame.timestamp, TimelineKind.FRAME,
                          f"Frame {v.frame.frame_number} · {v.frame.location_id or 'location not reported'}",
                          v)
            for v in page.items)
        if not page.has_more and mission.ended_at:
            if mission.status is MissionStatus.FAILED:
                entries.append(TimelineEntry(mission.ended_at, TimelineKind.MISSION_FAILED,
                                             f"Mission failed: {mission.failure_reason}"))
            else:
                entries.append(TimelineEntry(mission.ended_at, TimelineKind.MISSION_COMPLETED,
                                             "Mission completed"))
        return MissionTimeline(summary, tuple(entries), page.total, offset, page.has_more)

    def _require(self, mission_id: str) -> None:
        if self._missions.get(mission_id) is None:
            raise MissionNotFoundError(mission_id)

    def _views(self, frames: tuple[VideoFrame, ...]) -> tuple[FrameView, ...]:
        links = self._correlations.for_frames([f.frame_id for f in frames])
        return tuple(FrameView(f, links.get(f.frame_id)) for f in frames)
