from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from job_seeker.collection.runs import claim_next_run, request_run
from job_seeker.collection.service import CollectionService
from job_seeker.events import OutboxPublisher
from job_seeker.models import CollectionRun, Event, Job, Listing, Source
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
    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self.session_factory = session_factory
        self.adapters: dict[str, FakeAdapter] = {}
        self.now = T0

    async def add_source(self, kind: str, complete: bool = True) -> FakeAdapter:
        async with self.session_factory() as session, session.begin():
            session.add(Source(kind=kind, name=kind))
        self.adapters[kind] = FakeAdapter(kind, complete)
        return self.adapters[kind]

    async def run(self) -> CollectionRun:
        async with self.session_factory() as session, session.begin():
            await request_run(session, "manual", self.now)
            run_id = await claim_next_run(session, self.now)
        async with httpx.AsyncClient() as client:
            service = CollectionService(
                self.session_factory, client, self.adapters, OutboxPublisher(), lambda: self.now
            )
            await service.run(run_id)
        self.now += timedelta(days=1)
        async with self.session_factory() as session:
            return await session.get_one(CollectionRun, run_id)

    async def jobs(self) -> list[Job]:
        async with self.session_factory() as session:
            return list(await session.scalars(select(Job).order_by(Job.id)))

    async def event_types(self) -> list[str]:
        async with self.session_factory() as session:
            return list(await session.scalars(select(Event.type).order_by(Event.id)))


@pytest.fixture
def harness(session_factory: async_sessionmaker[AsyncSession]) -> Harness:
    return Harness(session_factory)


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
    async with harness.session_factory() as session:
        listings = list(await session.scalars(select(Listing)))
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
