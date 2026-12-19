"""Jobicy (jobicy.com): remote job board with a public JSON API.

Terms: credit Jobicy, poll at most hourly. The feed only covers the last 7 days, so a
Job missing from it is not necessarily closed.
"""

from datetime import datetime
from typing import Any, ClassVar

import httpx

from job_seeker.seniority import certain_seniority
from job_seeker.sources.base import FetchedJob, get_json

API = "https://jobicy.com/api/jobs"
MAX_PAGES = 10


class JobicyAdapter:
    kind: ClassVar[str] = "jobicy"
    complete: ClassVar[bool] = False

    async def fetch(self, client: httpx.AsyncClient, config: dict[str, Any]) -> list[FetchedJob]:
        params: dict[str, Any] = {
            "geo": config.get("geo", "latam,argentina"),
            "industry": config.get("industry", "engineering"),
            "count": 100,
        }
        jobs: list[FetchedJob] = []
        for _ in range(MAX_PAGES):
            body = await get_json(client, API, params)
            jobs.extend(_parse(item) for item in body["jobs"])
            if not body.get("hasMore") or not body.get("nextCursor"):
                break
            params["cursor"] = body["nextCursor"]
        return jobs


def _parse(item: dict[str, Any]) -> FetchedJob:
    published = item.get("pubDate")
    geo = item.get("jobGeo") or "Worldwide"
    return FetchedJob(
        external_id=str(item["id"]),
        url=item["url"],
        title=item["jobTitle"],
        company=item["companyName"],
        location=f"Remote ({' '.join(geo.split())})",
        description=item.get("jobDescription") or "",
        posted_at=datetime.fromisoformat(published) if published else None,
        raw=item,
        # Empty when the Job is open to any level.
        seniority=certain_seniority(
            item["jobTitle"], item.get("jobLevelSlugs") or [], labels_suffice=True
        ),
    )
