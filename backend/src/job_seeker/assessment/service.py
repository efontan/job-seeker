"""Triage and Evaluation of Jobs (ADR 0003).

Every collected Job is queued in `pending_assessments` and leaves it when it is rejected by
Triage or evaluated. Whatever stops the work (the spend cap, no Profile yet, a failing
model) leaves the Job there, so it only waits. So do the daily limit of Evaluations and the
filters of what is assessed without being asked for (ADR 0007).
"""

import asyncio
import logging
from collections.abc import Callable, Sequence
from datetime import UTC, datetime, timedelta, tzinfo
from typing import Any

from job_seeker.agent.interface import EVALUATION_CALL, Agent, AgentNotConfigured
from job_seeker.assessment import queries
from job_seeker.assessment.models import Evaluation, JobContent, TriageProbabilities
from job_seeker.db import Connection, Database
from job_seeker.events import EventConsumer, EventPublisher, JobCollected, JobEvaluated, SpendCapHit
from job_seeker.profile import Profile
from job_seeker.profile.queries import current_version
from job_seeker.spending import SpendCapReached, Spending, start_of_day
from job_seeker.spending.queries import count_calls_since, mark_cap_reached

logger = logging.getLogger(__name__)

CONCURRENT_JOBS = 10
FIRST_RETRY = timedelta(minutes=1)
LAST_RETRY = timedelta(hours=1)


class AssessmentService:
    def __init__(
        self,
        db: Database,
        agent: Agent,
        publisher: EventPublisher,
        collected: EventConsumer[JobCollected],
        tz: tzinfo,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._db = db
        self._agent = agent
        self._publisher = publisher
        self._clock = clock
        self._collected = collected
        self._tz = tz

    async def run_pending(self) -> None:
        """Assess every Job that is due, until none is left or model work has to stop. A new one
        starts as soon as another ends, so a slow Evaluation holds up nothing else."""
        async with self._db.begin() as conn:
            await queries.queue_newly_passed(conn)
        running: dict[asyncio.Task[None], dict[str, Any]] = {}
        stopping = False
        failures_in_a_row = 0
        try:
            while True:
                if not stopping:
                    running |= await self._start_next(list(running.values()))
                if not running:
                    return
                done, _ = await asyncio.wait(running, return_when=asyncio.FIRST_COMPLETED)
                for task in done:
                    del running[task]
                    failure = task.exception()
                    if failure is None:
                        failures_in_a_row = 0
                    elif isinstance(failure, SpendCapReached | AgentNotConfigured):
                        if not stopping:
                            logger.info("assessments paused: %s", failure)
                            if isinstance(failure, SpendCapReached):
                                await self._tell_cap_reached(failure.spending)
                        stopping = True
                    elif isinstance(failure, Exception):
                        # When everything fails, it is not about the Jobs. Try again at the
                        # next call.
                        failures_in_a_row += 1
                        stopping = stopping or failures_in_a_row >= CONCURRENT_JOBS
                    else:
                        raise failure
        finally:
            for task in running:
                task.cancel()
            await asyncio.gather(*running, return_exceptions=True)

    async def _start_next(
        self, running: list[dict[str, Any]]
    ) -> dict[asyncio.Task[None], dict[str, Any]]:
        """Start as many due Jobs as there is room for next to the `running` ones."""
        await self._collected.consume(_queue_collected)
        now = self._clock()
        async with self._db.begin() as conn:
            version = await current_version(conn)
            if version is None:  # nothing to measure Jobs against yet
                return {}
            evaluated = await count_calls_since(conn, EVALUATION_CALL, start_of_day(now, self._tz))
            items = await queries.next_due(
                conn,
                now,
                running=[item["job_id"] for item in running],
                # Those running may not be recorded yet. Counted twice, they only make others
                # wait until they end.
                evaluated_today=evaluated + sum(item["step"] == "evaluation" for item in running),
                limit=CONCURRENT_JOBS - len(running),
            )
        profile = Profile.model_validate(version["data"])
        return {
            asyncio.create_task(self._assess(item, version["id"], profile)): item for item in items
        }

    async def _assess(self, item: dict[str, Any], version_id: int, profile: Profile) -> None:
        job = JobContent(
            item["title"], item["company"], item["location"], item["description"], item["job_id"]
        )
        try:
            if item["step"] == "triage":
                probabilities, model = await self._agent.triage(job, profile)
                await self._save_triage(item, version_id, probabilities, model)
            else:
                evaluation, model = await self._agent.evaluate(job, profile)
                await self._save_evaluation(item, version_id, evaluation, model)
        except SpendCapReached, AgentNotConfigured:
            raise
        except Exception as exc:
            logger.warning(
                "%s of Job %s failed: %s", item["step"], item["job_id"], type(exc).__name__
            )
            await self._retry_later(item, str(exc))
            raise

    async def _save_triage(
        self, item: dict[str, Any], version_id: int, probabilities: TriageProbabilities, model: str
    ) -> None:
        job_id, requested_at = item["job_id"], item["requested_at"]
        async with self._db.begin() as conn:
            await queries.save_triage(conn, job_id, version_id, probabilities, model)
            if await queries.triage_outcome(conn, job_id) == "rejected":
                await queries.finish(conn, job_id, requested_at)
            else:
                await queries.move_to_evaluation(conn, job_id, requested_at)

    async def _save_evaluation(
        self, item: dict[str, Any], version_id: int, evaluation: Evaluation, model: str
    ) -> None:
        job_id = item["job_id"]
        async with self._db.begin() as conn:
            await queries.save_evaluation(conn, job_id, version_id, evaluation, model)
            await queries.finish(conn, job_id, item["requested_at"])
            await self._publisher.publish(conn, JobEvaluated(job_id))

    async def _tell_cap_reached(self, spending: Spending) -> None:
        today = start_of_day(self._clock(), self._tz).date()
        async with self._db.begin() as conn:
            if await mark_cap_reached(conn, today):
                event = SpendCapHit(f"{spending.cap_usd:.2f}", f"{spending.today_usd:.2f}")
                await self._publisher.publish(conn, event)

    async def _retry_later(self, item: dict[str, Any], error: str) -> None:
        async with self._db.begin() as conn:
            await queries.retry_later(
                conn,
                item["job_id"],
                item["requested_at"],
                error,
                now=self._clock(),
                first_wait=FIRST_RETRY,
                last_wait=LAST_RETRY,
            )


async def _queue_collected(conn: Connection, events: Sequence[JobCollected]) -> None:
    await queries.queue_for_triage(conn, [event.job_id for event in events])
