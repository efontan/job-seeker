"""Collection Run: fetch every enabled Source, keep new engineering Jobs, deduplicate by
Job Identity, and close Jobs that vanished from all their Sources."""

import asyncio
import logging
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta

import httpx
from sqlalchemy import exists, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from job_seeker.collection.engineering_filter import is_engineering_title
from job_seeker.events import CollectionRunFinished, EventPublisher, JobClosed, JobCollected
from job_seeker.identity import job_identity, normalize_company
from job_seeker.models import CollectionRun, Company, Job, Listing, Source
from job_seeker.sources import FetchedJob, SourceAdapter

logger = logging.getLogger(__name__)

MAX_JOB_AGE = timedelta(days=30)
SOURCE_TIMEOUT_SECONDS = 600


@dataclass
class SourceStats:
    fetched: int = 0
    not_engineering: int = 0
    too_old: int = 0
    new_jobs: int = 0
    new_listings: int = 0
    seen_again: int = 0
    gone: int = 0
    error: str | None = None


class CollectionService:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        client: httpx.AsyncClient,
        adapters: dict[str, SourceAdapter],
        publisher: EventPublisher,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._session_factory = session_factory
        self._client = client
        self._adapters = adapters
        self._publisher = publisher
        self._clock = clock

    async def run(self, run_id: int) -> str:
        """Execute a claimed Collection Run and return its final status."""
        # Every sighting in this run is stamped with its start time, so anything with
        # an older last_seen_at was not seen by this run.
        started = self._clock()
        async with self._session_factory() as session:
            sources = list(await session.scalars(select(Source).where(Source.enabled)))
        logger.info("collection run %s: fetching %d sources", run_id, len(sources))

        fetched = await asyncio.gather(*(self._fetch(source) for source in sources))
        stats = {source.name: SourceStats() for source in sources}

        async with self._session_factory() as session, session.begin():
            for source, result in zip(sources, fetched, strict=True):
                source_stats = stats[source.name]
                if isinstance(result, Exception):
                    source_stats.error = f"{type(result).__name__}: {result}"
                    continue
                source_stats.fetched = len(result)
                try:
                    async with session.begin_nested():
                        await self._persist(session, source, result, started, source_stats)
                        if self._adapters[source.kind].complete:
                            source_stats.gone = await self._mark_gone(session, source, started)
                except Exception as exc:  # one bad Source must not sink the run
                    logger.exception("collection run %s: source %s failed", run_id, source.name)
                    stats[source.name] = SourceStats(
                        fetched=len(result), error=f"{type(exc).__name__}: {exc}"
                    )

            await self._close_vanished_jobs(session, started)
            status = _status(list(stats.values()))
            run = await session.get_one(CollectionRun, run_id)
            run.status = status
            run.finished_at = self._clock()
            run.stats = {name: asdict(s) for name, s in stats.items()}
            await self._publisher.publish(session, CollectionRunFinished(run_id, status))

        logger.info("collection run %s finished: %s", run_id, status)
        return status

    async def _fetch(self, source: Source) -> list[FetchedJob] | Exception:
        adapter = self._adapters.get(source.kind)
        if adapter is None:
            return LookupError(f"no adapter for source kind {source.kind!r}")
        try:
            return await asyncio.wait_for(
                adapter.fetch(self._client, source.config), SOURCE_TIMEOUT_SECONDS
            )
        except Exception as exc:
            logger.warning("source %s fetch failed: %r", source.name, exc)
            return exc

    async def _persist(
        self,
        session: AsyncSession,
        source: Source,
        fetched: list[FetchedJob],
        now: datetime,
        stats: SourceStats,
    ) -> None:
        for item in fetched:
            listing = await session.scalar(
                select(Listing).where(
                    Listing.source_id == source.id, Listing.external_id == item.external_id
                )
            )
            if listing is not None:
                # Known Listing: stays attached to its Job even if the title was edited.
                listing.last_seen_at, listing.gone_at = now, None
                listing.url, listing.raw = item.url, item.raw
                job = await session.get_one(Job, listing.job_id)
                job.last_seen_at, job.closed_at = now, None
                stats.seen_again += 1
                continue

            if not is_engineering_title(item.title):
                stats.not_engineering += 1
                continue

            identity = job_identity(item.company, item.title, item.location)
            job = await session.scalar(select(Job).where(Job.identity_hash == identity))
            if job is None:
                # The age cutoff only applies to Jobs we don't know yet.
                if item.posted_at is not None and item.posted_at < now - MAX_JOB_AGE:
                    stats.too_old += 1
                    continue
                job = Job(
                    identity_hash=identity,
                    company_id=await self._company_id(session, item.company),
                    title=item.title,
                    location=item.location,
                    description=item.description,
                    posted_at=item.posted_at,
                    first_seen_at=now,
                    last_seen_at=now,
                )
                session.add(job)
                await session.flush()
                await self._publisher.publish(session, JobCollected(job.id))
                stats.new_jobs += 1
            else:
                job.last_seen_at, job.closed_at = now, None

            session.add(
                Listing(
                    job_id=job.id,
                    source_id=source.id,
                    external_id=item.external_id,
                    url=item.url,
                    raw=item.raw,
                    first_seen_at=now,
                    last_seen_at=now,
                )
            )
            await session.flush()
            stats.new_listings += 1

    async def _company_id(self, session: AsyncSession, name: str) -> int:
        normalized = normalize_company(name)
        company = await session.scalar(select(Company).where(Company.normalized_name == normalized))
        if company is None:
            company = Company(name=name.strip(), normalized_name=normalized)
            session.add(company)
            await session.flush()
        return company.id

    async def _mark_gone(self, session: AsyncSession, source: Source, started: datetime) -> int:
        result = await session.execute(
            update(Listing)
            .where(
                Listing.source_id == source.id,
                Listing.gone_at.is_(None),
                Listing.last_seen_at < started,
            )
            .values(gone_at=started)
        )
        return result.rowcount

    async def _close_vanished_jobs(self, session: AsyncSession, now: datetime) -> None:
        live_listing = exists().where(Listing.job_id == Job.id, Listing.gone_at.is_(None))
        vanished = await session.scalars(
            select(Job).where(Job.closed_at.is_(None), ~Job.is_manual, ~live_listing)
        )
        for job in vanished:
            job.closed_at = now
            await self._publisher.publish(session, JobClosed(job.id))


def _status(stats: list[SourceStats]) -> str:
    failed = sum(1 for s in stats if s.error)
    if failed == 0:
        return "succeeded"
    return "failed" if failed == len(stats) else "partial"
