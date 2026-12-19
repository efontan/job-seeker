"""Embeds every Job in the background, to search them by meaning (ADR 0008)."""

import logging
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from job_seeker.agent.interface import Agent, AgentNotConfigured
from job_seeker.db import Database
from job_seeker.html_text import html_to_text
from job_seeker.jobs import queries
from job_seeker.spending import SpendCapReached

logger = logging.getLogger(__name__)

BATCH = 20
# The model reads 8192 tokens, and what a Job is about is said early.
MAX_CHARS = 6000
FIRST_WAIT = timedelta(minutes=1)
LAST_WAIT = timedelta(hours=1)


class JobEmbedder:
    def __init__(
        self, db: Database, agent: Agent, clock: Callable[[], datetime] = lambda: datetime.now(UTC)
    ) -> None:
        self._db = db
        self._agent = agent
        self._clock = clock
        self._failures = 0
        self._not_before = datetime.min.replace(tzinfo=UTC)

    async def run_pending(self) -> None:
        """Embed the Jobs that are not yet. After a failure the rest waits, longer each time,
        since a failed call may have been paid for."""
        if self._clock() < self._not_before:
            return
        try:
            while await self._embed_batch():
                self._failures = 0
        except SpendCapReached, AgentNotConfigured:
            return  # free to try again
        except Exception as exc:
            logger.warning("embeddings wait: %s", type(exc).__name__)
            wait = min(FIRST_WAIT * 2 ** min(self._failures, 10), LAST_WAIT)
            self._failures += 1
            self._not_before = self._clock() + wait

    async def _embed_batch(self) -> bool:
        async with self._db.begin() as conn:
            jobs = await queries.jobs_to_embed(conn, BATCH)
        if not jobs:
            return False
        vectors = await self._agent.embed([_text(job) for job in jobs])
        async with self._db.begin() as conn:
            await queries.save_embeddings(
                conn, {job["id"]: vector for job, vector in zip(jobs, vectors, strict=True)}
            )
        return True


def _text(job: dict[str, Any]) -> str:
    heading = f"{job['title']}\n{job['company']}\n{job['location']}\n"
    return (heading + html_to_text(job["description"]))[:MAX_CHARS]
