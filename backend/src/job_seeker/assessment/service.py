"""Triage and Evaluation of Jobs (ADR 0003).

Every collected Job is queued in `pending_assessments` and leaves it when it is rejected by
Triage or evaluated. Whatever stops the work (the spend cap, no Profile yet, a failing
model) leaves the Job there, so it only waits.
"""

import asyncio
import logging
from collections.abc import Callable, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

from psycopg.types.json import Jsonb

from job_seeker.agent.interface import Agent, AgentNotConfigured
from job_seeker.assessment.models import Evaluation, JobContent, TriageProbabilities
from job_seeker.db import Connection, Database, execute, fetch_all, fetch_one
from job_seeker.events import EventConsumer, EventPublisher, JobCollected, JobEvaluated
from job_seeker.profile import Profile, current_version
from job_seeker.spending import SpendCapReached

logger = logging.getLogger(__name__)

CONCURRENT_JOBS = 5
FIRST_RETRY = timedelta(minutes=1)
LAST_RETRY = timedelta(hours=1)

# Jobs (as j) worth spending on: those the owner could still apply to.
ASSESSABLE = """
    j.closed_at IS NULL AND coalesce(j.application_status, '') NOT IN ('dismissed', 'rejected')
"""
# Assessable Jobs whose latest decision was made against an older Profile Version, with the
# step that decides them again. Those still pending get the current Profile anyway.
OUTDATED_JOBS = f"""
    SELECT j.id AS job_id,
           CASE WHEN e.job_id IS NULL THEN 'triage' ELSE 'evaluation' END AS step
    FROM jobs j
    LEFT JOIN evaluations e ON e.job_id = j.id
    LEFT JOIN triages t ON t.job_id = j.id
    WHERE {ASSESSABLE}
      AND coalesce(e.profile_version_id, t.profile_version_id)
          < (SELECT max(id) FROM profile_versions)
"""


async def count_assessments(conn: Connection) -> dict[str, int]:
    """How many Jobs wait for a model, and how many an older Profile Version decided."""
    return await fetch_one(
        conn,
        f"""
        SELECT (SELECT count(*) FROM pending_assessments p JOIN jobs j ON j.id = p.job_id
                WHERE {ASSESSABLE}) AS pending,
               (SELECT count(*) FROM ({OUTDATED_JOBS}) o
                WHERE o.job_id NOT IN (SELECT job_id FROM pending_assessments)) AS outdated
        """,
    )


async def queue_outdated(conn: Connection) -> int:
    """Queue every outdated Job to be decided again. Returns how many."""
    result = await execute(
        conn,
        f"""
        INSERT INTO pending_assessments (job_id, step) {OUTDATED_JOBS}
        ON CONFLICT (job_id) DO UPDATE
        SET step = excluded.step, requested_at = excluded.requested_at,
            attempts = 0, not_before = excluded.not_before, error = NULL
        """,
    )
    return result.rowcount


async def retry_now(conn: Connection) -> None:
    """End the waits of Jobs that failed, when what made them fail may have changed."""
    await execute(conn, "UPDATE pending_assessments SET attempts = 0, not_before = 'epoch'")


class AssessmentService:
    def __init__(
        self,
        db: Database,
        agent: Agent,
        publisher: EventPublisher,
        collected: EventConsumer[JobCollected],
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._db = db
        self._agent = agent
        self._publisher = publisher
        self._clock = clock
        self._collected = collected

    async def run_pending(self) -> None:
        """Assess every Job that is due, until none is left or model work has to stop."""
        async with self._db.begin() as conn:
            await _queue_newly_passed(conn)
        while True:
            await self._collected.consume(_queue_collected)
            async with self._db.begin() as conn:
                version = await current_version(conn)
                if version is None:  # nothing to measure Jobs against yet
                    return
                batch = await self._next_batch(conn)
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

    async def _next_batch(self, conn: Connection) -> list[dict[str, Any]]:
        """The owner waits for Manual Jobs; after them, the newest Jobs go first."""
        return await fetch_all(
            conn,
            f"""
            SELECT p.job_id, p.step, p.requested_at,
                   j.title, c.name AS company, j.location, j.description
            FROM pending_assessments p
            JOIN jobs j ON j.id = p.job_id
            JOIN companies c ON c.id = j.company_id
            WHERE p.not_before <= :now AND {ASSESSABLE}
            ORDER BY j.is_manual DESC, j.first_seen_at DESC, j.id DESC
            LIMIT :limit
            """,
            {"now": self._clock(), "limit": CONCURRENT_JOBS},
        )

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
        async with self._db.begin() as conn:
            await execute(
                conn,
                """
                INSERT INTO triages (job_id, profile_version_id, model,
                                     engineering, eligibility, company_origin, match)
                VALUES (:job_id, :version_id, :model,
                        :engineering, :eligibility, :company_origin, :match)
                ON CONFLICT (job_id) DO UPDATE
                SET profile_version_id = excluded.profile_version_id, model = excluded.model,
                    engineering = excluded.engineering, eligibility = excluded.eligibility,
                    company_origin = excluded.company_origin, match = excluded.match,
                    created_at = excluded.created_at
                """,
                {
                    "job_id": item["job_id"],
                    "version_id": version_id,
                    "model": model,
                    **probabilities.model_dump(),
                },
            )
            triage = await fetch_one(
                conn,
                "SELECT outcome FROM triage_outcomes WHERE job_id = :job_id",
                {"job_id": item["job_id"]},
            )
            if triage["outcome"] == "rejected":
                await _finish(conn, item)
            else:
                await execute(
                    conn,
                    """
                    UPDATE pending_assessments
                    SET step = 'evaluation', attempts = 0, error = NULL
                    WHERE job_id = :job_id AND requested_at = :requested_at
                    """,
                    item,
                )

    async def _save_evaluation(
        self, item: dict[str, Any], version_id: int, evaluation: Evaluation, model: str
    ) -> None:
        async with self._db.begin() as conn:
            await execute(
                conn,
                """
                INSERT INTO evaluations (job_id, profile_version_id, model, eligible,
                                         origin_unknown, match_score, rationale, facts)
                VALUES (:job_id, :version_id, :model, :eligible,
                        :origin_unknown, :match_score, :rationale, :facts)
                ON CONFLICT (job_id) DO UPDATE
                SET profile_version_id = excluded.profile_version_id, model = excluded.model,
                    eligible = excluded.eligible, origin_unknown = excluded.origin_unknown,
                    match_score = excluded.match_score, rationale = excluded.rationale,
                    facts = excluded.facts, created_at = excluded.created_at
                """,
                {
                    "job_id": item["job_id"],
                    "version_id": version_id,
                    "model": model,
                    "eligible": evaluation.eligible,
                    "origin_unknown": evaluation.origin_unknown,
                    "match_score": evaluation.match_score,
                    "rationale": evaluation.rationale,
                    "facts": Jsonb(evaluation.facts.model_dump(mode="json")),
                },
            )
            await _finish(conn, item)
            await self._publisher.publish(conn, JobEvaluated(item["job_id"]))

    async def _retry_later(self, item: dict[str, Any], error: str) -> None:
        """Wait 1 minute, then 4, 16... up to the longest wait."""
        async with self._db.begin() as conn:
            await execute(
                conn,
                """
                UPDATE pending_assessments
                SET attempts = attempts + 1, error = left(:error, 1000),
                    not_before = CAST(:now AS timestamptz) + least(
                        CAST(:first AS interval) * power(4, least(attempts, 10)),
                        CAST(:last AS interval))
                WHERE job_id = :job_id AND requested_at = :requested_at
                """,
                {
                    "error": error.replace("\0", ""),
                    "now": self._clock(),
                    "first": FIRST_RETRY,
                    "last": LAST_RETRY,
                    "job_id": item["job_id"],
                    "requested_at": item["requested_at"],
                },
            )


async def _queue_collected(conn: Connection, events: Sequence[JobCollected]) -> None:
    await execute(
        conn,
        """
        INSERT INTO pending_assessments (job_id, step)
        SELECT unnest(CAST(:job_ids AS int[])), 'triage'
        ON CONFLICT DO NOTHING
        """,
        {"job_ids": [event.job_id for event in events]},
    )


async def _queue_newly_passed(conn: Connection) -> None:
    """Queue Jobs that Triage rejected under thresholds the owner has lowered since."""
    await execute(
        conn,
        """
        INSERT INTO pending_assessments (job_id, step)
        SELECT t.job_id, 'evaluation' FROM triage_outcomes t
        WHERE t.outcome <> 'rejected'
          AND NOT EXISTS (SELECT FROM evaluations e WHERE e.job_id = t.job_id)
        ON CONFLICT DO NOTHING
        """,
    )


async def _finish(conn: Connection, item: dict[str, Any]) -> None:
    """Take a Job off the queue, unless it was requested again in the meantime."""
    await execute(
        conn,
        "DELETE FROM pending_assessments WHERE job_id = :job_id AND requested_at = :requested_at",
        {"job_id": item["job_id"], "requested_at": item["requested_at"]},
    )
