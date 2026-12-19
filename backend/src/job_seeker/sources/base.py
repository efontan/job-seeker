import asyncio
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, ClassVar, Protocol

import httpx

from job_seeker.seniority import Seniority


@dataclass(frozen=True)
class FetchedJob:
    """One Job as a Source reports it, before deduplication."""

    external_id: str
    url: str
    title: str
    company: str
    location: str
    description: str
    posted_at: datetime | None
    raw: dict[str, Any] = field(repr=False)
    # The highest level the Job may be at; None unless certain.
    seniority: Seniority | None = None


class SourceAdapter(Protocol):
    kind: ClassVar[str]
    # True when one fetch returns every open Job of the Source, so a Listing missing
    # from it is gone. False for feeds limited to a time window (e.g. last 7 days).
    complete: ClassVar[bool]

    async def fetch(self, client: httpx.AsyncClient, config: dict[str, Any]) -> list[FetchedJob]:
        """Fetch all Jobs, using the Source's own filters. Raise on failure."""
        ...


def remote_location(regions: list[str]) -> str:
    """A short, stable location label for a remote Job open to the given regions."""
    if not regions:
        return "Remote (Worldwide)"
    if len(regions) <= 3:
        return f"Remote ({', '.join(regions)})"
    return f"Remote ({len(regions)} countries)"


RETRY_STATUSES = {429, 502, 503, 504}


async def get_json(
    client: httpx.AsyncClient,
    url: str,
    params: dict[str, Any] | None = None,
    *,
    attempts: int = 4,
    backoff_seconds: float = 15.0,
) -> Any:
    """GET and decode JSON, retrying rate limits and transient errors with backoff
    (honoring Retry-After when given)."""
    for attempt in range(1, attempts + 1):
        response = await client.get(url, params=params)
        if response.status_code not in RETRY_STATUSES or attempt == attempts:
            response.raise_for_status()
            return response.json()
        retry_after = response.headers.get("Retry-After", "")
        delay = float(retry_after) if retry_after.isdigit() else backoff_seconds * attempt
        await asyncio.sleep(delay)
    raise AssertionError("unreachable")
