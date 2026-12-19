"""Get on Board (getonbrd.com): LATAM tech job board with a public JSON API."""

from datetime import UTC, datetime
from typing import Any, ClassVar

import httpx

from job_seeker.seniority import certain_seniority
from job_seeker.sources.base import FetchedJob, get_json

API = "https://www.getonbrd.com/api/v0"
DEFAULT_CATEGORIES = [
    "programming",
    "sysadmin-devops-qa",
    "mobile-developer",
    "machine-learning-ai",
]
MAX_PAGES = 20
# Their /seniorities endpoint. The employer picks one, so it can be relied on.
SENIORITIES = {1: "entry level", 2: "junior", 3: "semi senior", 4: "senior", 5: "expert"}


class GetOnBoardAdapter:
    kind: ClassVar[str] = "getonboard"
    complete: ClassVar[bool] = True

    async def fetch(self, client: httpx.AsyncClient, config: dict[str, Any]) -> list[FetchedJob]:
        jobs: list[FetchedJob] = []
        for category in config.get("categories", DEFAULT_CATEGORIES):
            for page in range(1, MAX_PAGES + 1):
                body = await get_json(
                    client,
                    f"{API}/categories/{category}/jobs",
                    {"per_page": 100, "page": page, "expand": '["company"]'},
                )
                jobs.extend(_parse(item) for item in body["data"])
                if page >= body["meta"]["total_pages"]:
                    break
        return jobs


def _location(attrs: dict[str, Any], company_country: str | None) -> str:
    countries = [c for c in attrs.get("countries") or [] if c != "Remote"]
    modality = attrs.get("remote_modality")
    if modality == "fully_remote":
        return "Remote"
    if modality == "remote_local":
        return f"Remote ({', '.join(countries) or company_country or 'local'})"
    places = ", ".join(countries) or company_country or "Unknown"
    return f"Hybrid ({places})" if modality == "hybrid" else places


def _seniority_labels(attrs: dict[str, Any]) -> list[str]:
    level = (attrs.get("seniority") or {}).get("data")
    return [SENIORITIES.get(int(level["id"]), "unknown")] if level else []


def _parse(item: dict[str, Any]) -> FetchedJob:
    attrs = item["attributes"]
    company = attrs["company"]["data"]["attributes"]
    sections = [attrs.get(k) for k in ("description", "functions", "desirable", "benefits")]
    published = attrs.get("published_at")
    return FetchedJob(
        external_id=item["id"],
        url=item["links"]["public_url"],
        title=attrs["title"],
        company=company["name"],
        location=_location(attrs, company.get("country")),
        description="\n".join(s for s in sections if s),
        posted_at=datetime.fromtimestamp(published, UTC) if published else None,
        raw=item,
        seniority=certain_seniority(attrs["title"], _seniority_labels(attrs), labels_suffice=True),
    )
