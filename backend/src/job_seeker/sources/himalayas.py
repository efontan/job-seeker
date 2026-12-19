"""Himalayas (himalayas.app): remote job board with a public search API.

Terms: keep applicationLink unchanged and link back to Himalayas.
"""

import asyncio
from datetime import UTC, datetime
from typing import Any, ClassVar

import httpx

from job_seeker.seniority import certain_seniority
from job_seeker.sources.base import FetchedJob, get_json, remote_location

API = "https://himalayas.app/jobs/api/search"
DEFAULT_QUERIES = ["engineer", "developer"]
MAX_PAGES = 100
# Unauthenticated limits are low; ~40 requests/minute stays under them.
PAGE_DELAY_SECONDS = 1.5


class HimalayasAdapter:
    kind: ClassVar[str] = "himalayas"
    complete: ClassVar[bool] = True

    def __init__(self, page_delay: float = PAGE_DELAY_SECONDS) -> None:
        self._page_delay = page_delay

    async def fetch(self, client: httpx.AsyncClient, config: dict[str, Any]) -> list[FetchedJob]:
        country = config.get("country", "AR")
        by_id: dict[str, FetchedJob] = {}  # queries overlap
        for query in config.get("queries", DEFAULT_QUERIES):
            for page in range(1, MAX_PAGES + 1):
                body = await get_json(
                    client,
                    API,
                    # Without gigs that train AI models: labelling data, rating answers.
                    {"q": query, "country": country, "page": page, "ai_training": "hide"},
                )
                for item in body["jobs"]:
                    job = _parse(item)
                    by_id[job.external_id] = job
                if not body["jobs"] or int(body["offset"]) + int(body["limit"]) >= int(
                    body["totalCount"]
                ):
                    break
                await asyncio.sleep(self._page_delay)
        return list(by_id.values())


def _parse(item: dict[str, Any]) -> FetchedJob:
    published = item.get("pubDate")
    return FetchedJob(
        external_id=item["guid"],
        url=item["applicationLink"],
        title=item["title"],
        company=item["companyName"],
        location=remote_location(item.get("locationRestrictions") or []),
        description=item.get("description") or "",
        posted_at=datetime.fromtimestamp(int(published), UTC) if published else None,
        raw=item,
        # Jobs that state no level are labelled too, mostly "Mid-level", so a label is not enough.
        seniority=certain_seniority(
            item["title"], item.get("seniority") or [], labels_suffice=False
        ),
    )
