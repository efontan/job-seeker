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
from job_seeker.events import EventConsumer, EventPublisher, JobCollected, JobEvaluated
from job_seeker.profile import Profile
from job_seeker.profile.queries import current_version
from job_seeker.spending import SpendCapReached, start_of_day
from job_seeker.spending.queries import count_calls_since

logger = logging.getLogger(__name__)

CONCURRENT_JOBS = 5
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
        """Assess every Job that is due, until none is left or model work has to stop."""
        async with self._db.begin() as conn:
            await queries.queue_newly_passed(conn)
        while True:
            await self._collected.consume(_queue_collected)
            async with self._db.begin() as conn:
                version = await current_version(conn)
                if version is None:  # nothing to measure Jobs against yet
                    return
                now = self._clock()
                batch = await queries.next_due(
                    conn,
                    now,
                    evaluated_today=await count_calls_since(
                        conn, EVALUATION_CALL, start_of_day(now, self._tz)
                    ),
                    limit=CONCURRENT_JOBS,
                )
            if not batch:
                return
            profile = Profile.model_validate(version["data"])
            results = await asyncio.gather(
                *(self._assess(item, version["id"], profile) for item in batch),
                return_exceptions=True,
            )
            failures = [result for result in results if isinstance(result, BaseException)]
            for failure in failures:
                if isinstance(failure, SpendCapReached | AgentNotConfigured):
                    logger.info("assessments paused: %s", failure)
                    return
                if not isinstance(failure, Exception):
                    raise failure
            # When everything fails, it is not about the Jobs. Try again at the next call.
            if len(failures) == len(batch):
                return

    async def _assess(self, item: dict[str, Any], version_id: int, profile: Profile) -> None:
        job = JobContent(item["title"], item["company"], item["location"], item["description"])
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
