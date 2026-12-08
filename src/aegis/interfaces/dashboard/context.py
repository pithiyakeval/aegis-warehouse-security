"""The read-only snapshot every page renders from, built once per Streamlit run."""
from __future__ import annotations

from dataclasses import dataclass

from aegis.application.ingestion import SecurityPipeline
from aegis.domain.incidents.entities import Incident
from aegis.domain.observations import ParsedObservation


@dataclass(frozen=True)
class DashboardContext:
    pipeline: SecurityPipeline
    last: ParsedObservation | None          # the most recent frame, if any
    stats: dict[str, int]
    incidents: list[Incident]
    open_count: int

    @classmethod
    def build(cls, pipeline: SecurityPipeline) -> DashboardContext:
        return cls(
            pipeline=pipeline,
            last=pipeline.frames[-1].parsed if pipeline.frames else None,
            stats=pipeline.stats(),
            incidents=pipeline.incidents.incidents,
            open_count=len(pipeline.incidents.open_incidents()),
        )
