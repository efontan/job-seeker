from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest

from job_seeker.collection.queries import claim_next_run
from job_seeker.collection.runs import request_run
from job_seeker.collection.service import CollectionService
from job_seeker.db import Database, execute
from job_seeker.events import OutboxPublisher
from job_seeker.seniority import Seniority
from job_seeker.sources import FetchedJob

pytestmark = pytest.mark.integration

T0 = datetime(2026, 12, 18, 12, 0, tzinfo=UTC)


def item(
    external_id: str,
    title: str = "Senior Backend Engineer",
    company: str = "Acme",
    location: str = "Remote (LATAM)",
    posted_at: datetime | None = None,
) -> FetchedJob:
    return FetchedJob(
        external_id=external_id,
        url=f"https://example.com/{external_id}",
        title=title,
        company=company,
        location=location,
        description="",
        posted_at=posted_at,
        raw={"id": external_id},
    )


@dataclass
class FakeAdapter:
    """Returns whatever the test sets in `result` (a list, or an exception to raise)."""

    kind: str
    complete: bool = True
    result: list[FetchedJob] | Exception = field(default_factory=list)

    async def fetch(self, client: httpx.AsyncClient, config: dict[str, Any]) -> list[FetchedJob]:
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


class Harness:
    def __init__(self, db: Database) -> None:
        self.db = db
        self.adapters: dict[str, FakeAdapter] = {}
        self.now = T0

    async def add_source(self, kind: str, complete: bool = True) -> FakeAdapter:
        async with self.db.begin() as conn:
            await execute(
                conn, "INSERT INTO sources (kind, name) VALUES (:kind, :kind)", {"kind": kind}
            )
        self.adapters[kind] = FakeAdapter(kind, complete)
        return self.adapters[kind]

    async def run(self) -> Any:
        async with self.db.begin() as conn:
            await request_run(conn, "manual", self.now)
            run_id = await claim_next_run(conn, self.now)
        async with httpx.AsyncClient() as client:
            service = CollectionService(
                self.db, client, self.adapters, OutboxPublisher(), lambda: self.now
            )
            await service.run(run_id)
        self.now += timedelta(days=1)
        [run] = await self.rows("SELECT * FROM collection_runs WHERE id = :id", id=run_id)
        return run

    async def rows(self, sql: str, **params: Any) -> list[Any]:
        async with self.db.begin() as conn:
            return list(await execute(conn, sql, params))

    async def jobs(self) -> list[Any]:
        return await self.rows("SELECT * FROM jobs ORDER BY id")

    async def event_types(self) -> list[str]:
        return [event.type for event in await self.rows("SELECT type FROM events ORDER BY id")]


@pytest.fixture
def harness(db: Database) -> Harness:
    return Harness(db)


async def test_same_job_on_two_sources_becomes_one_job_with_two_listings(harness) -> None:
    a = await harness.add_source("a")
    b = await harness.add_source("b")
    a.result = [
        item("a1", "Sr. Backend Engineer", "Acme Inc.", "LATAM - Remote"),
        item("a2", "Account Executive"),
    ]
    b.result = [item("b1", "Senior Backend Engineer (Remote)", "ACME", "Remote (Latin America)")]

    run = await harness.run()

    jobs = await harness.jobs()
    assert len(jobs) == 1
    listings = await harness.rows("SELECT external_id FROM listings")
    assert {listing.external_id for listing in listings} == {"a1", "b1"}
    assert run.status == "succeeded"
    assert run.stats["a"]["not_engineering"] == 1
    assert run.stats["b"]["new_jobs"] == 0 and run.stats["b"]["new_listings"] == 1
    assert await harness.event_types() == ["JobCollected", "CollectionRunFinished"]


async def test_job_closes_when_gone_from_every_source_and_reopens_when_back(harness) -> None:
    a = await harness.add_source("a")
    b = await harness.add_source("b")
    shared = item("a1")
    a.result, b.result = [shared, item("a2", "Frontend Engineer")], [item("b1")]
    await harness.run()

    # Gone from one of its two Sources: still open.
    a.result = [item("a2", "Frontend Engineer")]
    await harness.run()
    assert [j.closed_at for j in await harness.jobs()] == [None, None]

    # Gone from both: closed.
    b.result = []
    await harness.run()
    backend, frontend = await harness.jobs()
    assert backend.closed_at is not None and frontend.closed_at is None
    assert (await harness.event_types()).count("JobClosed") == 1

    # Back on one Source: reopened as the same Job, not a new one.
    a.result = [shared, item("a2", "Frontend Engineer")]
    await harness.run()
    reopened, _ = await harness.jobs()
    assert reopened.id == backend.id and reopened.closed_at is None


async def test_failing_source_does_not_sink_the_run_or_close_its_jobs(harness) -> None:
    a = await harness.add_source("a")
    b = await harness.add_source("b")
    a.result, b.result = [item("a1")], [item("b1", "Data Engineer")]
    await harness.run()

    a.result = httpx.ConnectError("boom")
    b.result = [item("b1", "Data Engineer"), item("b2", "QA Engineer")]
    run = await harness.run()

    assert run.status == "partial"
    assert "ConnectError" in run.stats["a"]["error"]
    assert run.stats["b"]["new_jobs"] == 1
    assert all(job.closed_at is None for job in await harness.jobs())


async def test_incomplete_source_never_closes_jobs(harness) -> None:
    feed = await harness.add_source("feed", complete=False)
    feed.result = [item("f1")]
    await harness.run()

    feed.result = []  # dropped out of a 7-day window, maybe still open
    await harness.run()

    assert (await harness.jobs())[0].closed_at is None


async def test_age_cutoff_only_applies_to_jobs_not_seen_before(harness) -> None:
    a = await harness.add_source("a")
    b = await harness.add_source("b")
    a.result = [
        item("old", "Backend Engineer", posted_at=T0 - timedelta(days=31)),
        item("recent", "Frontend Engineer", posted_at=T0 - timedelta(days=20)),
    ]
    run = await harness.run()
    assert run.stats["a"]["too_old"] == 1
    assert [j.title for j in await harness.jobs()] == ["Frontend Engineer"]

    # 15 days later the known Job is 35 days old: still tracked, and a new Listing of
    # it on another Source still attaches to it.
    harness.now = T0 + timedelta(days=15)
    a.result = [item("recent", "Frontend Engineer", posted_at=T0 - timedelta(days=20))]
    b.result = [item("b-recent", "Frontend Engineer", posted_at=T0 - timedelta(days=20))]
    run = await harness.run()

    assert run.stats["a"]["seen_again"] == 1
    assert run.stats["b"]["new_listings"] == 1 and run.stats["b"]["too_old"] == 0
    assert len(await harness.jobs()) == 1


async def test_a_listing_repeated_in_one_fetch_is_stored_once(harness) -> None:
    a = await harness.add_source("a")
    a.result = [item("a1"), item("a1"), item("a2", "Frontend Engineer")]

    run = await harness.run()

    assert run.status == "succeeded"
    assert (run.stats["a"]["new_listings"], run.stats["a"]["seen_again"]) == (2, 1)
    assert len(await harness.rows("SELECT id FROM listings")) == 2


@pytest.mark.parametrize(
    "hostile",
    [
        {"description": "NUL \0 character"},
        {"description": "broken \ud800 Unicode"},
        {"raw": {"nested": [{"deep": "NUL \0"}]}},
        {"raw": {"number": float("nan")}},
        {"title": "Engineer " + "x" * 500},
        {"company": "\ufb03" * 200},  # one character that normalizes to three
        {"url": "javascript:alert(1)"},
        {"url": "http://[broken"},
    ],
)
async def test_a_malformed_job_is_skipped_without_losing_the_rest(harness, hostile) -> None:
    a = await harness.add_source("a")
    a.result = [
        item("a1", "Data Engineer"),
        replace(item("bad", "Security Engineer"), **hostile),
        item("a2", "QA Engineer"),
    ]

    run = await harness.run()

    assert run.status == "succeeded"
    assert run.stats["a"]["malformed"] == 1
    assert [job.title for job in await harness.jobs()] == ["Data Engineer", "QA Engineer"]


async def test_a_source_that_cannot_be_stored_does_not_undo_the_others(
    harness, monkeypatch
) -> None:
    # Whatever validation does not foresee still only fails its own Source.
    monkeypatch.setattr("job_seeker.collection.service.problem_with", lambda item: None)
    a = await harness.add_source("a")
    b = await harness.add_source("b")
    a.result = [item("a1", "Data Engineer"), item("a2", "QA Engineer", location="x" * 501)]
    b.result = [item("b1")]

    run = await harness.run()

    assert run.status == "partial"
    assert run.stats["a"]["error"] and run.stats["a"]["new_jobs"] == 0
    assert [job.title for job in await harness.jobs()] == ["Senior Backend Engineer"]
    assert await harness.event_types() == ["JobCollected", "CollectionRunFinished"]


async def test_the_certain_seniority_of_a_listing_follows_its_source(harness) -> None:
    a = await harness.add_source("a")
    a.result = [item("a1")]
    await harness.run()
    a.result = [replace(item("a1"), seniority=Seniority.SEMI_SENIOR)]
    await harness.run()
    [listing] = await harness.rows("SELECT seniority FROM listings")
    assert listing.seniority == "semi_senior"
