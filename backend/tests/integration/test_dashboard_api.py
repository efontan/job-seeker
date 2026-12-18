from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest

from job_seeker.api.app import create_app
from job_seeker.config import Settings
from job_seeker.models import CollectionRun, Company, Job, Listing, Source
from job_seeker.worker.__main__ import tick

pytestmark = pytest.mark.integration

NOW = datetime.now(UTC)


@pytest.fixture
async def client(session_factory, database_url) -> AsyncIterator[httpx.AsyncClient]:
    app = create_app(Settings(database_url=database_url, frontend_dist=Path("/nonexistent")))
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        yield client


@pytest.fixture
async def jobs(session_factory) -> dict[str, int]:
    """Four Jobs over two Sources; returns their ids by title."""

    def job(title: str, company: Company, sources: list[Source], days_ago: int, **extra) -> Job:
        seen = NOW - timedelta(days=days_ago)
        return Job(
            identity_hash=title,
            title=title,
            company=company,
            location="Remote (LATAM)",
            first_seen_at=seen,
            last_seen_at=seen,
            listings=[
                Listing(
                    source=source,
                    external_id=title,
                    url=f"https://example.com/{title}",
                    raw={},
                    first_seen_at=seen,
                    last_seen_at=seen,
                )
                for source in sources
            ],
            **{"posted_at": seen, **extra},
        )

    acme = Company(name="Acme", normalized_name="acme")
    globex = Company(name="Globex", normalized_name="globex")
    alpha, beta = Source(kind="alpha", name="Alpha"), Source(kind="beta", name="Beta")
    rows = [
        job("Backend Engineer", acme, [alpha, beta], 1, description="We use 100% Python"),
        job("Frontend Engineer", acme, [alpha], 5, application_status="saved"),
        job("Data Engineer", globex, [beta], 10, application_status="dismissed", posted_at=None),
        job("SRE", globex, [beta], 20, closed_at=NOW),
    ]
    async with session_factory() as session, session.begin():
        session.add_all(rows)
    return {row.title: row.id for row in rows}


@pytest.mark.parametrize(
    ("params", "expected"),
    [
        ({}, ["Backend Engineer", "Frontend Engineer", "Data Engineer"]),
        ({"closed": "closed"}, ["SRE"]),
        ({"closed": "all", "q": "globex"}, ["Data Engineer", "SRE"]),
        ({"q": "ACME backend"}, ["Backend Engineer"]),
        # LIKE wildcards are literal text.
        ({"q": "100%"}, ["Backend Engineer"]),
        ({"q": "_"}, []),
        ({"application_status": "saved"}, ["Frontend Engineer"]),
        ({"application_status": ["none", "saved"]}, ["Backend Engineer", "Frontend Engineer"]),
        ({"found_within_days": 7}, ["Backend Engineer", "Frontend Engineer"]),
        # Jobs without a posting date can't match a posting-date filter.
        ({"posted_within_days": 15}, ["Backend Engineer", "Frontend Engineer"]),
        ({"sort": "posted"}, ["Backend Engineer", "Frontend Engineer", "Data Engineer"]),
        ({"sort": "title"}, ["Backend Engineer", "Data Engineer", "Frontend Engineer"]),
    ],
)
async def test_job_filters(client, jobs, params, expected) -> None:
    body = (await client.get("/api/jobs", params=params)).json()

    assert [job["title"] for job in body["items"]] == expected
    assert body["total"] == len(expected)


async def test_source_filter_returns_a_job_once_with_all_its_listings(client, jobs) -> None:
    sources = {s["name"]: s["id"] for s in (await client.get("/api/sources")).json()}

    alpha = (await client.get("/api/jobs", params={"source_id": sources["Alpha"]})).json()
    both = (await client.get("/api/jobs", params={"source_id": list(sources.values())})).json()

    assert [job["title"] for job in alpha["items"]] == ["Backend Engineer", "Frontend Engineer"]
    assert [entry["source"]["name"] for entry in alpha["items"][0]["listings"]] == ["Alpha", "Beta"]
    assert both["total"] == 3


async def test_pages_cover_every_job_once(client, jobs) -> None:
    pages = [
        (await client.get("/api/jobs", params={"limit": 2, "offset": offset})).json()
        for offset in (0, 2)
    ]

    assert [page["total"] for page in pages] == [3, 3]
    assert [job["title"] for page in pages for job in page["items"]] == [
        "Backend Engineer",
        "Frontend Engineer",
        "Data Engineer",
    ]


async def test_bulk_application_status_change(client, jobs) -> None:
    async def statuses() -> dict[str, str | None]:
        items = (await client.get("/api/jobs", params={"closed": "all"})).json()["items"]
        return {job["title"]: job["application_status"] for job in items}

    async def change(ids: list[int], status: str | None) -> httpx.Response:
        return await client.post(
            "/api/jobs/application-status", json={"job_ids": ids, "application_status": status}
        )

    # A Closed Job can still be tracked; unknown ids are ignored.
    response = await change([jobs["Backend Engineer"], jobs["SRE"], 999_999], "applied")
    assert response.json() == {"updated": 2}
    assert await statuses() == {
        "Backend Engineer": "applied",
        "Frontend Engineer": "saved",
        "Data Engineer": "dismissed",
        "SRE": "applied",
    }

    await change([jobs["Frontend Engineer"]], None)
    assert (await statuses())["Frontend Engineer"] is None

    assert (await change([jobs["SRE"]], "ghosted")).status_code == 422
    assert (await statuses())["SRE"] == "applied"


async def test_source_health_comes_from_the_last_run_that_fetched_it(
    client, jobs, session_factory
) -> None:
    async with session_factory() as session, session.begin():
        for stats in (
            {"Alpha": {"fetched": 3, "error": None}, "Beta": {"fetched": 0, "error": "boom"}},
            {"Alpha": {"fetched": 4, "error": None}},  # Beta was disabled
            {"error": "worker interrupted"},
        ):
            session.add(
                CollectionRun(trigger="manual", status="partial", finished_at=NOW, stats=stats)
            )

    alpha, beta = (await client.get("/api/sources")).json()

    assert (alpha["last_run"]["fetched"], alpha["last_run"]["error"]) == (4, None)
    assert beta["last_run"]["error"] == "boom"
    assert (alpha["open_jobs"], beta["open_jobs"]) == (2, 2)

    disabled = await client.patch(f"/api/sources/{beta['id']}", json={"enabled": False})
    assert disabled.json()["enabled"] is False
    assert [s["enabled"] for s in (await client.get("/api/sources")).json()] == [True, False]


async def test_the_worker_follows_the_saved_collection_time(client, session_factory) -> None:
    class FakeService:
        def __init__(self) -> None:
            self.runs: list[int] = []

        async def run(self, run_id: int) -> None:
            self.runs.append(run_id)

    service = FakeService()
    # A zone where it is now about noon, so 23:59 is ahead and 00:00 is past.
    offset = 12 - datetime.now(UTC).hour
    zone = f"Etc/GMT{-offset:+d}" if offset else "Etc/GMT"
    settings = Settings(collection_timezone=zone)

    saved = await client.put("/api/settings", json={"collection_time": "23:59"})
    assert saved.json()["collection_time"] == "23:59"
    await tick(settings, session_factory, service)
    assert service.runs == []

    await client.put("/api/settings", json={"collection_time": "00:00"})
    await tick(settings, session_factory, service)
    assert len(service.runs) == 1

    assert (await client.put("/api/settings", json={"collection_time": "25:00"})).status_code == 422
    assert (await client.get("/api/settings")).json()["collection_time"] == "00:00"


async def test_frontend_routes_load_the_app_but_unknown_api_paths_do_not(
    database_url, tmp_path
) -> None:
    (tmp_path / "index.html").write_text("the app")
    app = create_app(Settings(database_url=database_url, frontend_dist=tmp_path))
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        assert (await client.get("/jobs/12")).text == "the app"
        assert (await client.get("/api/nope")).status_code == 404
        assert (await client.get("/assets/missing.js")).status_code == 404
