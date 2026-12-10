"""Shared API schemas: pagination, errors, query parameters and documented time semantics."""
from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime
from typing import Annotated, Any, Generic, TypeVar

from fastapi import Path, Query
from pydantic import BaseModel, Field

from aegis.core.pagination import Page
from aegis.domain.values import IDENTIFIER_PATTERN, SiteTime
from aegis.interfaces.api.errors import ApiError

T = TypeVar("T")

MAX_PAGE_SIZE = 100
DEFAULT_PAGE_SIZE = 20

SITE_TIME = ("Site-local time as ISO 8601 WITHOUT a UTC offset, e.g. 2026-12-08T00:30:00. AEGIS stores "
             "the local time of the monitored site and does not convert or assume a timezone; values with an "
             "offset (Z, +05:30) are rejected.")
SYSTEM_TIME = "System record time in UTC (ISO 8601 with offset). Not a site-local event time."

MissionIdPath = Annotated[str, Path(pattern=IDENTIFIER_PATTERN, max_length=64,
                                    description="Mission ID (letters, digits, `_`, `.`, `-`; max 64).",
                                    examples=["AEGIS-DEMO-001"])]
FrameIdPath = Annotated[str, Path(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}-F[0-9]{6,9}$", max_length=80,
                                  description="Frame ID: `<mission_id>-F<frame number, 6+ digits>`.",
                                  examples=["AEGIS-DEMO-001-F012811"])]
IncidentIdPath = Annotated[str, Path(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}-I[0-9]{3,9}$", max_length=80,
                                     description="Mission incident ID: `<mission_id>-I<ordinal, 3+ digits>`.",
                                     examples=["AEGIS-SCRIPTED-DAY-I001"])]
EvidenceIdPath = Annotated[str, Path(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,119}$", max_length=120,
                                     description="Any evidence ID: mission, frame (`-F`), telemetry (`-T`), "
                                                 "detection (`-D`), rule hit (`-H`), incident (`-I`), "
                                                 "notification (`-N`) or audit entry (`AUD-n`).",
                                     examples=["AEGIS-SCRIPTED-DAY-F000003-H01"])]


class PaginationMeta(BaseModel):
    page: int = Field(description="Requested page, starting at 1.")
    page_size: int = Field(description="Maximum items per page.")
    total_items: int = Field(description="Number of items matching the request across all pages.")
    total_pages: int = Field(description="Number of pages (0 when nothing matches).")


class PageResponse(BaseModel, Generic[T]):
    items: list[T]
    pagination: PaginationMeta


class ErrorBody(BaseModel):
    code: str = Field(description="Stable machine-readable error code (see docs/API.md).",
                      examples=["MISSION_NOT_FOUND"])
    message: str = Field(description="Human-readable, operator-safe explanation.")
    details: Any = Field(default=None, description="Optional structured detail, e.g. invalid fields.")


class ErrorResponse(BaseModel):
    error: ErrorBody


@dataclass(frozen=True)
class PageParams:
    page: int
    page_size: int

    @property
    def offset(self) -> int:
        return (self.page - 1) * self.page_size

    def meta(self, total: int) -> PaginationMeta:
        return PaginationMeta(page=self.page, page_size=self.page_size, total_items=total,
                              total_pages=math.ceil(total / self.page_size) if total else 0)


def page_params(
    page: Annotated[int, Query(ge=1, le=1_000_000, description="Page number, starting at 1.")] = 1,
    page_size: Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE,
                                    description=f"Items per page (1-{MAX_PAGE_SIZE}).")] = DEFAULT_PAGE_SIZE,
) -> PageParams:
    return PageParams(page, page_size)


def page_meta(params: PageParams, page: Page[Any]) -> PaginationMeta:
    return params.meta(page.total)


@dataclass(frozen=True)
class TimeRange:
    start: datetime | None
    end: datetime | None


def time_range(
    start_time: Annotated[SiteTime | None, Query(description=f"Inclusive lower bound. {SITE_TIME}")] = None,
    end_time: Annotated[SiteTime | None, Query(description=f"Inclusive upper bound. {SITE_TIME}")] = None,
) -> TimeRange:
    if start_time and end_time and end_time < start_time:
        raise ApiError(422, "INVALID_TIME_RANGE", "end_time is before start_time.")
    return TimeRange(start_time, end_time)


# Documented error responses, reused by the routers.
def errors(*statuses: int) -> dict[int | str, dict[str, Any]]:
    text = {400: "Request rejected", 401: "A valid API key is required (authentication enabled)",
            403: "Refused: needs the operator key, or (without authentication) the local machine",
            404: "Not found", 409: "Conflicts with the current state", 422: "Invalid request",
            429: "Rate limit reached; see Retry-After", 500: "Unexpected server error",
            502: "The language model returned an unusable reply",
            503: "Database or language model unavailable"}
    return {s: {"model": ErrorResponse, "description": text[s]} for s in statuses}
