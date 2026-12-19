"""Each adapter parses its recorded fixture (real responses, trimmed)."""

import json
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest

from job_seeker.sources.base import get_json
from job_seeker.sources.getonboard import GetOnBoardAdapter
from job_seeker.sources.himalayas import HimalayasAdapter
from job_seeker.sources.jobicy import JobicyAdapter

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures" / "sources"


def _client(fixture: str, requests: list[httpx.Request]) -> httpx.AsyncClient:
    body = json.loads((FIXTURES / fixture).read_text())

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json=body)

    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


async def test_getonboard_parses_jobs_and_uses_programming_category() -> None:
    requests: list[httpx.Request] = []
    async with _client("getonboard_programming_page1.json", requests) as client:
        jobs = await GetOnBoardAdapter().fetch(client, {"categories": ["programming"]})

    assert len(requests) == 1  # single page
    assert "/categories/programming/jobs" in requests[0].url.path
    job = jobs[0]
    assert job.title == "Technical Lead IA (Cloud AWS, Arquitectura & Desarrollo)"
    assert job.company == "CoyanServices"
    assert job.location == "Remote (CL)"  # remote within the company's country
    assert job.seniority == "lead"  # labelled Senior, titled Lead
    assert job.url.startswith("https://www.getonbrd.com/jobs/")
    assert job.posted_at == datetime.fromtimestamp(1797463867, UTC)
    assert job.description


async def test_himalayas_summarizes_location_restrictions_and_dedupes_queries() -> None:
    requests: list[httpx.Request] = []
    async with _client("himalayas_search_page1.json", requests) as client:
        jobs = await HimalayasAdapter(page_delay=0).fetch(client, {})

    # Two default queries return the same fixture: Jobs are deduplicated by guid.
    assert len(requests) == 2
    assert all(r.url.params["country"] == "AR" for r in requests)
    assert all(r.url.params["ai_training"] == "hide" for r in requests)
    assert len(jobs) == 4
    by_title = {j.title: j for j in jobs}
    assert (
        by_title["Senior Software Engineer, Quality Engineering"].location == "Remote (Worldwide)"
    )
    multi = next(j for j in jobs if j.title.startswith("Integration Engineer"))
    assert multi.location.startswith("Remote (") and "countries" in multi.location
    assert multi.url.startswith("https://himalayas.app/")
    # Only its label names a level, and theirs are not certain.
    labelled = next(j for j in jobs if j.raw["seniority"] == ["Mid-level"])
    assert labelled.seniority is None


async def test_jobicy_parses_jobs_and_sends_latam_filters() -> None:
    requests: list[httpx.Request] = []
    async with _client("jobicy_page1.json", requests) as client:
        jobs = await JobicyAdapter().fetch(client, {})

    assert len(requests) == 1  # hasMore is false
    assert requests[0].url.params["geo"] == "latam,argentina"
    assert requests[0].url.params["industry"] == "engineering"
    job = jobs[0]
    assert job.external_id == "163048"
    assert job.location == "Remote (Brazil)"
    assert job.seniority in ("senior", "lead")
    assert job.posted_at is not None and job.posted_at.tzinfo is not None
    # Extra spaces in the feed's geo list are collapsed.
    assert any(j.location == "Remote (LATAM, Canada, Europe)" for j in jobs)


async def test_get_json_retries_rate_limits_then_gives_up() -> None:
    statuses = iter([429, 503, 200])

    def flaky(request: httpx.Request) -> httpx.Response:
        status = next(statuses)
        return httpx.Response(status, json={"ok": True} if status == 200 else {})

    async with httpx.AsyncClient(transport=httpx.MockTransport(flaky)) as client:
        assert await get_json(client, "https://x.test", backoff_seconds=0) == {"ok": True}

    always_limited = httpx.MockTransport(lambda request: httpx.Response(429))
    async with httpx.AsyncClient(transport=always_limited) as client:
        with pytest.raises(httpx.HTTPStatusError):
            await get_json(client, "https://x.test", attempts=2, backoff_seconds=0)
