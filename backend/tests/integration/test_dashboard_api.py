from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from psycopg.types.json import Jsonb

from job_seeker.api.app import create_app
from job_seeker.config import Settings
from job_seeker.db import execute, fetch_one
from job_seeker.worker.__main__ import tick
from tests.conftest import serve

pytestmark = pytest.mark.integration

NOW = datetime.now(UTC)


@pytest.fixture
async def client(db, database_url) -> AsyncIterator[httpx.AsyncClient]:
    app = create_app(Settings(database_url=database_url, frontend_dist=Path("/nonexistent")))
    async with serve(app) as client:
        yield client


@pytest.fixture
async def jobs(db) -> dict[str, int]:
    """Four Jobs over two Sources; returns their ids by title."""
    rows = [
        # title, Company, Sources, days since found, other columns
        ("Backend Engineer", "Acme", ["Alpha", "Beta"], 1, {"description": "We use 100% Python"}),
        ("Frontend Engineer", "Acme", ["Alpha"], 5, {"application_status": "saved"}),
        (
            "Data Engineer",
            "Globex",
            ["Beta"],
            10,
            {"application_status": "dismissed", "posted_at": None},
        ),
        ("SRE", "Globex", ["Beta"], 20, {"closed_at": NOW}),
    ]
    ids = {}
    async with db.begin() as conn:
        await execute(conn, "INSERT INTO sources (kind, name) VALUES ('a', 'Alpha'), ('b', 'Beta')")
        await execute(
            conn,
            "INSERT INTO companies (name, normalized_name)"
            " VALUES ('Acme', 'acme'), ('Globex', 'globex')",
        )
        for title, company, sources, days_ago, extra in rows:
            seen = NOW - timedelta(days=days_ago)
            job = {
                "title": title,
                "company": company,
                "seen": seen,
                "posted_at": seen,
                "description": "",
                "closed_at": None,
                "application_status": None,
                **extra,
            }
            row = await fetch_one(
                conn,
                """
                INSERT INTO jobs (identity_hash, company_id, title, location, description,
                                  posted_at, first_seen_at, last_seen_at, closed_at,
                                  application_status)
                SELECT :title, id, :title, 'Remote (LATAM)', :description,
                       :posted_at, :seen, :seen, :closed_at, :application_status
                FROM companies WHERE name = :company
                RETURNING id
                """,
                job,
            )
            ids[title] = row["id"]
            await execute(
                conn,
                """
                INSERT INTO listings (job_id, source_id, external_id, url, raw,
                                      first_seen_at, last_seen_at)
                SELECT :job_id, id, :title, 'https://example.com', '{}', :seen, :seen
                FROM sources WHERE name = ANY(:sources) ORDER BY name
                """,
                {"job_id": ids[title], "title": title, "seen": seen, "sources": sources},
            )
    return ids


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


async def test_source_health_comes_from_the_last_run_that_fetched_it(client, jobs, db) -> None:
    async with db.begin() as conn:
        for stats in (
            {"Alpha": {"fetched": 3, "error": None}, "Beta": {"fetched": 0, "error": "boom"}},
            {"Alpha": {"fetched": 4, "error": None}},  # Beta was disabled
            {"error": "worker interrupted"},
        ):
            await execute(
                conn,
                "INSERT INTO collection_runs (trigger, status, finished_at, stats)"
                " VALUES ('manual', 'partial', :now, :stats)",
                {"now": NOW, "stats": Jsonb(stats)},
            )

    alpha, beta = (await client.get("/api/sources")).json()

    assert (alpha["last_run"]["fetched"], alpha["last_run"]["error"]) == (4, None)
    assert beta["last_run"]["error"] == "boom"
    assert (alpha["open_jobs"], beta["open_jobs"]) == (2, 2)

    disabled = await client.patch(f"/api/sources/{beta['id']}", json={"enabled": False})
    assert disabled.json()["enabled"] is False
    assert [s["enabled"] for s in (await client.get("/api/sources")).json()] == [True, False]


async def test_the_worker_follows_the_saved_collection_time(client, db) -> None:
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

    saved = await client.patch("/api/settings", json={"collection_time": "23:59"})
    assert saved.json()["collection_time"] == "23:59"
    await tick(settings, db, service)
    assert service.runs == []

    await client.patch("/api/settings", json={"collection_time": "00:00"})
    await tick(settings, db, service)
    assert len(service.runs) == 1

    assert (
        await client.patch("/api/settings", json={"collection_time": "25:00"})
    ).status_code == 422
    assert (await client.get("/api/settings")).json()["collection_time"] == "00:00"


async def test_frontend_routes_load_the_app_but_unknown_api_paths_do_not(
    database_url, tmp_path
) -> None:
    (tmp_path / "index.html").write_text("the app")
    app = create_app(Settings(database_url=database_url, frontend_dist=tmp_path))
    async with serve(app) as client:
        assert (await client.get("/jobs/12")).text == "the app"
        assert (await client.get("/api/nope")).status_code == 404
        assert (await client.get("/assets/missing.js")).status_code == 404
