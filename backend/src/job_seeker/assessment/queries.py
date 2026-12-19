"""Queries over Triages, Evaluations and the queue of Jobs waiting for them."""

from datetime import datetime, timedelta
from typing import Any

from psycopg.types.json import Jsonb

from job_seeker.assessment.models import Evaluation, TriageProbabilities
from job_seeker.db import Connection, execute, fetch_all, fetch_one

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


async def queue_for_triage(conn: Connection, job_ids: list[int]) -> None:
    await execute(
        conn,
        """
        INSERT INTO pending_assessments (job_id, step)
        SELECT unnest(CAST(:job_ids AS int[])), 'triage'
        ON CONFLICT DO NOTHING
        """,
        {"job_ids": job_ids},
    )


async def queue_newly_passed(conn: Connection) -> None:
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


async def next_due(conn: Connection, now: datetime, limit: int) -> list[dict[str, Any]]:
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
        {"now": now, "limit": limit},
    )


async def save_triage(
    conn: Connection, job_id: int, version_id: int, probabilities: TriageProbabilities, model: str
) -> None:
    await execute(
        conn,
        """
        INSERT INTO triages (job_id, profile_version_id, model,
                             profession, eligibility, company_origin, match)
        VALUES (:job_id, :version_id, :model,
                :profession, :eligibility, :company_origin, :match)
        ON CONFLICT (job_id) DO UPDATE
        SET profile_version_id = excluded.profile_version_id, model = excluded.model,
            profession = excluded.profession, eligibility = excluded.eligibility,
            company_origin = excluded.company_origin, match = excluded.match,
            created_at = excluded.created_at
        """,
        {
            "job_id": job_id,
            "version_id": version_id,
            "model": model,
            **probabilities.model_dump(),
        },
    )


async def triage_outcome(conn: Connection, job_id: int) -> str:
    triage = await fetch_one(
        conn,
        "SELECT outcome FROM triage_outcomes WHERE job_id = :job_id",
        {"job_id": job_id},
    )
    return triage["outcome"]


async def move_to_evaluation(conn: Connection, job_id: int, requested_at: datetime) -> None:
    """Does nothing if the Job was requested again in the meantime."""
    await execute(
        conn,
        """
        UPDATE pending_assessments
        SET step = 'evaluation', attempts = 0, error = NULL
        WHERE job_id = :job_id AND requested_at = :requested_at
        """,
        {"job_id": job_id, "requested_at": requested_at},
    )


async def save_evaluation(
    conn: Connection, job_id: int, version_id: int, evaluation: Evaluation, model: str
) -> None:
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
            "job_id": job_id,
            "version_id": version_id,
            "model": model,
            "eligible": evaluation.eligible,
            "origin_unknown": evaluation.origin_unknown,
            "match_score": evaluation.match_score,
            "rationale": evaluation.rationale,
            "facts": Jsonb(evaluation.facts.model_dump(mode="json")),
        },
    )


async def retry_later(
    conn: Connection,
    job_id: int,
    requested_at: datetime,
    error: str,
    *,
    now: datetime,
    first_wait: timedelta,
    last_wait: timedelta,
) -> None:
    """Wait `first_wait`, and 4 times longer after each failure, up to `last_wait`."""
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
            "now": now,
            "first": first_wait,
            "last": last_wait,
            "job_id": job_id,
            "requested_at": requested_at,
        },
    )


async def finish(conn: Connection, job_id: int, requested_at: datetime) -> None:
    """Take a Job off the queue, unless it was requested again in the meantime."""
    await execute(
        conn,
        "DELETE FROM pending_assessments WHERE job_id = :job_id AND requested_at = :requested_at",
        {"job_id": job_id, "requested_at": requested_at},
    )
