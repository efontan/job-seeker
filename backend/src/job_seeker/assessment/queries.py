"""Queries over Triages, Evaluations and the queue of Jobs waiting for them."""

from datetime import datetime, timedelta
from typing import Any

from psycopg.types.json import Jsonb

from job_seeker.assessment.models import Evaluation, TriageProbabilities
from job_seeker.db import Connection, execute, fetch_all, fetch_one

# Jobs posted longer ago are not assessed on their own.
MAX_POSTED_AGE = timedelta(days=14)

# Jobs (as j) worth spending on: those the owner could still apply to.
ASSESSABLE = """
    j.closed_at IS NULL AND coalesce(j.application_status, '') NOT IN ('dismissed', 'rejected')
"""
# Those the owner is after, which are worth assessing whatever the filters say.
TRACKED = "coalesce(j.application_status, '') IN ('saved', 'applied', 'interviewing', 'offer')"
TOO_OLD = "coalesce(j.posted_at, j.first_seen_at) < CAST(:posted_since AS timestamptz)"
# The highest level the Job may be at. Null, for unknown, unless every Listing is certain.
SENIORITY = """(
    SELECT CASE WHEN bool_and(l.seniority IS NOT NULL) THEN max(l.seniority) END
    FROM listings l WHERE l.job_id = j.id
)"""
BELOW_MIN_SENIORITY = f"coalesce({SENIORITY} < (SELECT min_seniority FROM settings), false)"
# Why a Job (as j, with its place in the queue as p) is not assessed unless the owner asks, or
# null. Only what is certain counts (ADR 0007).
SKIP_REASON = f"""
    CASE WHEN j.is_manual OR {TRACKED} OR p.scope = 'requested' THEN NULL
         WHEN {TOO_OLD} AND p.scope IS DISTINCT FROM 'older' THEN 'too_old'
         WHEN {BELOW_MIN_SENIORITY} THEN 'below_min_seniority' END
"""
# Assessable Jobs whose latest decision was made against an older Profile Version, with the
# step that decides them again. `older` tells those that only their age leaves out.
OUTDATED_JOBS = f"""
    SELECT j.id AS job_id,
           CASE WHEN e.job_id IS NULL THEN 'triage' ELSE 'evaluation' END AS step,
           NOT (j.is_manual OR {TRACKED}) AND {TOO_OLD} AS older
    FROM jobs j
    LEFT JOIN evaluations e ON e.job_id = j.id
    LEFT JOIN triages t ON t.job_id = j.id
    WHERE {ASSESSABLE}
      AND coalesce(e.profile_version_id, t.profile_version_id)
          < (SELECT max(id) FROM profile_versions)
      AND (j.is_manual OR {TRACKED} OR NOT {BELOW_MIN_SENIORITY})
"""


def posted_since(now: datetime) -> datetime:
    """The `posted_since` parameter of the conditions above."""
    return now - MAX_POSTED_AGE


async def count_assessments(conn: Connection, now: datetime) -> dict[str, int]:
    """How many Jobs wait for a model, and how many an older Profile Version decided: the ones
    that Re-evaluate covers, and older ones."""
    return await fetch_one(
        conn,
        f"""
        WITH outdated AS (
            SELECT o.older FROM ({OUTDATED_JOBS}) o
            LEFT JOIN pending_assessments p ON p.job_id = o.job_id
            WHERE p.job_id IS NULL OR (o.older AND p.scope = 'automatic')
        )
        SELECT (SELECT count(*) FROM pending_assessments p JOIN jobs j ON j.id = p.job_id
                WHERE {ASSESSABLE} AND {SKIP_REASON} IS NULL) AS pending,
               (SELECT count(*) FROM outdated WHERE NOT older) AS outdated,
               (SELECT count(*) FROM outdated WHERE older) AS outdated_older
        """,
        {"posted_since": posted_since(now)},
    )


async def queue_outdated(conn: Connection, now: datetime, *, older: bool = False) -> int:
    """Queue the outdated Jobs to be decided again: the recent ones and those the owner is
    after, or the older ones. Returns how many."""
    result = await execute(
        conn,
        f"""
        INSERT INTO pending_assessments (job_id, step, scope)
        SELECT job_id, step, :scope FROM ({OUTDATED_JOBS}) o WHERE o.older = :older
        ON CONFLICT (job_id) DO UPDATE
        SET step = excluded.step, requested_at = excluded.requested_at,
            attempts = 0, not_before = excluded.not_before, error = NULL,
            scope = CASE WHEN pending_assessments.scope = 'requested'
                         THEN 'requested' ELSE excluded.scope END
        """,
        {
            "posted_since": posted_since(now),
            "older": older,
            "scope": "older" if older else "automatic",
        },
    )
    return result.rowcount


async def request_evaluation(conn: Connection, job_id: int) -> bool:
    """Queue a Job for Evaluation whatever the filters, the daily limit or Triage say. False if
    there is no such Job or it is not assessable."""
    result = await execute(
        conn,
        f"""
        INSERT INTO pending_assessments (job_id, step, scope)
        SELECT j.id, 'evaluation', 'requested' FROM jobs j
        WHERE j.id = :job_id AND {ASSESSABLE}
        ON CONFLICT (job_id) DO UPDATE
        SET step = excluded.step, scope = excluded.scope, requested_at = excluded.requested_at,
            attempts = 0, not_before = excluded.not_before, error = NULL
        """,
        {"job_id": job_id},
    )
    return result.rowcount > 0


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


async def next_due(
    conn: Connection, now: datetime, *, running: list[int], evaluated_today: int, limit: int
) -> list[dict[str, Any]]:
    """The next Jobs to assess, besides the `running` ones. Those the owner asked for come first
    and have no daily limit; then the newest, and the older ones asked for in bulk at the end."""
    return await fetch_all(
        conn,
        f"""
        WITH due AS (
            SELECT p.job_id, p.step, p.requested_at, j.first_seen_at,
                   j.is_manual OR p.scope = 'requested' AS asked_for,
                   p.scope = 'older' AS older
            FROM pending_assessments p
            JOIN jobs j ON j.id = p.job_id
            WHERE p.not_before <= :now AND {ASSESSABLE} AND {SKIP_REASON} IS NULL
              AND p.job_id <> ALL(CAST(:running AS int[]))
        ), numbered AS (
            SELECT *, row_number() OVER (
                PARTITION BY step, asked_for ORDER BY older, first_seen_at DESC, job_id DESC
            ) AS position
            FROM due
        )
        SELECT n.job_id, n.step, n.requested_at,
               j.title, c.name AS company, j.location, j.description
        FROM numbered n
        JOIN jobs j ON j.id = n.job_id
        JOIN companies c ON c.id = j.company_id
        WHERE n.asked_for OR n.step = 'triage'
           OR n.position <= (SELECT daily_evaluation_limit FROM settings) - :evaluated_today
        ORDER BY n.asked_for DESC, n.older, n.first_seen_at DESC, n.job_id DESC
        LIMIT :limit
        """,
        {
            "now": now,
            "posted_since": posted_since(now),
            "running": running,
            "evaluated_today": evaluated_today,
            "limit": limit,
        },
    )


async def save_triage(
    conn: Connection, job_id: int, version_id: int, probabilities: TriageProbabilities, model: str
) -> None:
    await execute(
        conn,
        """
        WITH latest AS (
            INSERT INTO triages (job_id, profile_version_id, model,
                                 profession, eligibility, company_origin, match)
            VALUES (:job_id, :version_id, :model,
                    :profession, :eligibility, :company_origin, :match)
            ON CONFLICT (job_id) DO UPDATE
            SET profile_version_id = excluded.profile_version_id, model = excluded.model,
                profession = excluded.profession, eligibility = excluded.eligibility,
                company_origin = excluded.company_origin, match = excluded.match,
                created_at = excluded.created_at
            RETURNING *
        )
        INSERT INTO triage_history (job_id, profile_version_id, model, profession, eligibility,
                                    company_origin, match, created_at)
        SELECT job_id, profile_version_id, model, profession, eligibility,
               company_origin, match, created_at
        FROM latest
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
        WITH latest AS (
            INSERT INTO evaluations (job_id, profile_version_id, model, eligible,
                                     origin_unknown, match_score, rationale, facts)
            VALUES (:job_id, :version_id, :model, :eligible,
                    :origin_unknown, :match_score, :rationale, :facts)
            ON CONFLICT (job_id) DO UPDATE
            SET profile_version_id = excluded.profile_version_id, model = excluded.model,
                eligible = excluded.eligible, origin_unknown = excluded.origin_unknown,
                match_score = excluded.match_score, rationale = excluded.rationale,
                facts = excluded.facts, created_at = excluded.created_at
            RETURNING *
        )
        INSERT INTO evaluation_history (job_id, profile_version_id, model, eligible,
                                        origin_unknown, match_score, rationale, facts, created_at)
        SELECT job_id, profile_version_id, model, eligible,
               origin_unknown, match_score, rationale, facts, created_at
        FROM latest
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
