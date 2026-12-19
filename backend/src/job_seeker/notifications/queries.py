"""Queries over Match Notifications and the Jobs they are about."""

from datetime import datetime
from typing import Any

from job_seeker.application_status import ApplicationStatus
from job_seeker.db import Connection, execute, fetch_one
from job_seeker.jobs.queries import set_application_status

# Jobs (as j) that are still news to the owner.
UNDECIDED = "j.closed_at IS NULL AND j.application_status IS NULL"


async def queue_matches(conn: Connection, job_ids: list[int]) -> None:
    """Queue those of these Jobs, just evaluated, that are matches and were not announced. The
    threshold that counts is the one at this time, not when the message is sent."""
    # What an earlier Evaluation queued is decided again by the latest.
    await execute(
        conn,
        "DELETE FROM match_notifications WHERE sent_at IS NULL AND job_id = ANY(:job_ids)",
        {"job_ids": job_ids},
    )
    await execute(
        conn,
        f"""
        INSERT INTO match_notifications (job_id)
        SELECT j.id FROM jobs j JOIN evaluations e ON e.job_id = j.id
        WHERE j.id = ANY(:job_ids) AND {UNDECIDED} AND e.eligible
          AND e.match_score >= (SELECT notification_threshold FROM settings)
        ON CONFLICT DO NOTHING
        """,
        {"job_ids": job_ids},
    )


async def next_unsent(conn: Connection, now: datetime) -> dict[str, Any] | None:
    """The Job to announce next, unless it closed or the owner acted on it since."""
    return await fetch_one(
        conn,
        f"""
        SELECT j.id, j.title, j.location, c.name AS company,
               e.match_score, e.rationale, e.origin_unknown, e.facts,
               (SELECT l.url FROM listings l WHERE l.job_id = j.id
                ORDER BY l.gone_at IS NOT NULL, l.id LIMIT 1) AS url
        FROM match_notifications n
        JOIN jobs j ON j.id = n.job_id
        JOIN companies c ON c.id = j.company_id
        JOIN evaluations e ON e.job_id = j.id
        WHERE n.sent_at IS NULL AND n.retry_at <= :now AND {UNDECIDED}
        ORDER BY n.queued_at, j.id LIMIT 1
        """,
        {"now": now},
    )


async def mark_sent(conn: Connection, job_id: int, now: datetime) -> None:
    await execute(
        conn,
        "UPDATE match_notifications SET sent_at = :now WHERE job_id = :job_id",
        {"now": now, "job_id": job_id},
    )


async def postpone(conn: Connection, job_id: int, until: datetime) -> None:
    await execute(
        conn,
        "UPDATE match_notifications SET retry_at = :until WHERE job_id = :job_id",
        {"until": until, "job_id": job_id},
    )


async def retry_now(conn: Connection) -> None:
    """End the waits of rejected messages, when what made them fail may have changed."""
    await execute(conn, "UPDATE match_notifications SET retry_at = 'epoch' WHERE sent_at IS NULL")


async def save_or_dismiss(conn: Connection, job_id: int, status: ApplicationStatus) -> str | None:
    """Save or dismiss a Job, unless the owner has gone further with it. Returns the
    Application Status it ends up with, or None if there is no such Job."""
    job = await fetch_one(
        conn,
        "SELECT application_status FROM jobs WHERE id = CAST(:job_id AS bigint) FOR UPDATE",
        {"job_id": job_id},
    )
    if job is None:
        return None
    if job["application_status"] not in (None, "saved", "dismissed"):
        return job["application_status"]
    await set_application_status(conn, [job_id], status)
    return status
