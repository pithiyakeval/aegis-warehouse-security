"""Value types shared by the video and telemetry domain models."""
from __future__ import annotations

from datetime import datetime
from typing import Annotated

from pydantic import AfterValidator, Field, StringConstraints

# Caller-supplied identifiers (missions, drones, sources, properties). A strict
# alphabet keeps them safe in file names, URLs, logs and LLM evidence citations.
IDENTIFIER_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$"
Identifier = Annotated[str, StringConstraints(strip_whitespace=True, pattern=IDENTIFIER_PATTERN)]

# Free-form context. JSON scalars only, so records stay serialisable and small.
MetadataValue = str | int | float | bool | None
Metadata = Annotated[dict[str, MetadataValue], Field(max_length=50)]

OptionalLocation = Annotated[str | None, StringConstraints(strip_whitespace=True, max_length=64)]


def _site_local(ts: datetime) -> datetime:
    """AEGIS stores naive site-local time; night rules depend on the local hour.

    Timezone-aware values are rejected rather than guessed at: the ingestion
    adapter that knows the site's timezone must convert them first.
    """
    if ts.tzinfo is not None:
        raise ValueError(
            "timestamps must be naive site-local time; convert timezone-aware values at ingestion"
        )
    return ts


SiteTime = Annotated[datetime, AfterValidator(_site_local)]


def none_if_blank(value: str | None) -> str | None:
    return value if value else None
