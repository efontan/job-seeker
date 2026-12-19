"""Collection Run: fetch every enabled Source, keep new engineering Jobs, deduplicate by
Job Identity, and close Jobs that vanished from all their Sources."""

import asyncio
import logging
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx

from job_seeker.collection import queries
from job_seeker.collection.engineering_filter import is_engineering_title
from job_seeker.collection.validation import problem_with
from job_seeker.db import Connection, Database
from job_seeker.events import CollectionRunFinished, EventPublisher, JobClosed
from job_seeker.identity import job_identity
from job_seeker.jobs.queries import jobs_by_identity, lock_new_jobs
from job_seeker.jobs.service import insert_job
from job_seeker.sources import FetchedJob, SourceAdapter
from job_seeker.sources.queries import sources_to_fetch

logger = logging.getLogger(__name__)

MAX_JOB_AGE = timedelta(days=30)
SOURCE_TIMEOUT_SECONDS = 600


@dataclass
class SourceStats:
    fetched: int = 0
    malformed: int = 0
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
        db: Database,
        client: httpx.AsyncClient,
        adapters: dict[str, SourceAdapter],
        publisher: EventPublisher,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._db = db
        self._client = client
        self._adapters = adapters
        self._publisher = publisher
        self._clock = clock

    async def run(self, run_id: int) -> str:
        """Execute a claimed Collection Run and return its final status."""
        # Every sighting in this run is stamped with its start time, so anything with
        # an older last_seen_at was not seen by this run.
        started = self._clock()
        async with self._db.begin() as conn:
            sources = await sources_to_fetch(conn)
        logger.info("collection run %s: fetching %d sources", run_id, len(sources))

        fetched = await asyncio.gather(*(self._fetch(source) for source in sources))
        stats = {source["name"]: SourceStats() for source in sources}

        async with self._db.begin() as conn:
            await lock_new_jobs(conn)
            for source, result in zip(sources, fetched, strict=True):
                source_stats = stats[source["name"]]
                if isinstance(result, Exception):
                    source_stats.error = f"{type(result).__name__}: {result}"
                    continue
                source_stats.fetched = len(result)
                try:
                    async with conn.begin_nested():  # a savepoint
                        await self._persist(conn, source["id"], result, started, source_stats)
                        if self._adapters[source["kind"]].complete:
                            source_stats.gone = await queries.mark_unseen_listings_gone(
                                conn, source["id"], started
                            )
                except Exception as exc:  # one bad Source must not sink the run
                    logger.exception("collection run %s: source %s failed", run_id, source["name"])
                    stats[source["name"]] = SourceStats(
                        fetched=len(result), error=f"{type(exc).__name__}: {exc}"
                    )

            await self._close_vanished_jobs(conn, started)
            status = _status(list(stats.values()))
            await queries.finish_run(
                conn,
                run_id,
                status,
                {name: asdict(source_stats) for name, source_stats in stats.items()},
                self._clock(),
            )
            await self._publisher.publish(conn, CollectionRunFinished(run_id, status))

        logger.info("collection run %s finished: %s", run_id, status)
        return status

    async def _fetch(self, source: dict[str, Any]) -> list[FetchedJob] | Exception:
        adapter = self._adapters.get(source["kind"])
        if adapter is None:
            return LookupError(f"no adapter for source kind {source['kind']!r}")
        try:
            return await asyncio.wait_for(
                adapter.fetch(self._client, source["config"]), SOURCE_TIMEOUT_SECONDS
            )
        except Exception as exc:
            logger.warning("source %s fetch failed: %r", source["name"], exc)
            return exc

    async def _persist(
        self,
        conn: Connection,
        source_id: int,
        fetched: list[FetchedJob],
        now: datetime,
        stats: SourceStats,
    ) -> None:
        fetched = self._without_malformed(fetched, source_id, stats)
        # What is already known is read up front and written back in batches, so the
        # number of queries depends on how many Jobs are new, not on how many were fetched.
        job_by_listing = await queries.jobs_by_listing(
            conn, source_id, [item.external_id for item in fetched]
        )
        job_by_identity = await jobs_by_identity(
            conn, [job_identity(i.company, i.title, i.location) for i in fetched]
        )
        seen_jobs: set[int] = set()
        seen_listings: list[FetchedJob] = []
        new_listings: list[tuple[int, FetchedJob]] = []

        for item in fetched:
            if item.external_id in job_by_listing:
                # Known Listing: stays attached to its Job even if the title was edited.
                seen_jobs.add(job_by_listing[item.external_id])
                seen_listings.append(item)
                stats.seen_again += 1
                continue

            if not is_engineering_title(item.title):
                stats.not_engineering += 1
                continue

            identity = job_identity(item.company, item.title, item.location)
            job_id = job_by_identity.get(identity)
            if job_id is None:
                # The age cutoff only applies to Jobs we don't know yet.
                if item.posted_at is not None and item.posted_at < now - MAX_JOB_AGE:
                    stats.too_old += 1
                    continue
                job_id = await insert_job(
                    conn,
                    self._publisher,
                    title=item.title,
                    company=item.company,
                    location=item.location,
                    description=item.description,
                    posted_at=item.posted_at,
                    now=now,
                )
                job_by_identity[identity] = job_id
                stats.new_jobs += 1
            else:
                seen_jobs.add(job_id)

            new_listings.append((job_id, item))
            job_by_listing[item.external_id] = job_id
            stats.new_listings += 1

        await queries.add_listings(conn, source_id, new_listings, now)
        # After the inserts: a Source may return the same Listing twice in one fetch.
        await queries.update_seen_listings(conn, source_id, seen_listings, now)
        await queries.update_seen_jobs(conn, list(seen_jobs), now)

    def _without_malformed(
        self, fetched: list[FetchedJob], source_id: int, stats: SourceStats
    ) -> list[FetchedJob]:
        sound = []
        for item in fetched:
            if problem := problem_with(item):
                logger.warning(
                    "source %s: skipped Job %.200r: %s", source_id, item.external_id, problem
                )
                stats.malformed += 1
            else:
                sound.append(item)
        return sound

    async def _close_vanished_jobs(self, conn: Connection, now: datetime) -> None:
        for job_id in await queries.close_vanished_jobs(conn, now):
            await self._publisher.publish(conn, JobClosed(job_id))


def _status(stats: list[SourceStats]) -> str:
    failed = sum(1 for s in stats if s.error)
    if failed == 0:
        return "succeeded"
    return "failed" if failed == len(stats) else "partial"
