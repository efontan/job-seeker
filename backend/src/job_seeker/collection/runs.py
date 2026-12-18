"""Requesting, scheduling and claiming Collection Runs. The API requests runs; the
worker schedules the daily one and executes whatever is requested."""

from datetime import datetime, time, timedelta, tzinfo
from typing import Any

from job_seeker.db import Connection, execute, fetch_one

RUN_COLUMNS = "id, trigger, status, requested_at, started_at, finished_at, stats"


def next_scheduled_run(
    last_run_at: datetime | None,
    last_scheduled_at: datetime | None,
    now: datetime,
    tz: tzinfo,
    at: time,
) -> datetime:
    """When the daily run is due: today's `at` (in `tz`), or tomorrow's if any run was
    requested at or after today's, or today's scheduled run already happened (the owner
    may have changed `at` since). A past due time means "run now"."""
    local_now = now.astimezone(tz)
    due = datetime.combine(local_now.date(), at, tzinfo=tz)
    covered = last_run_at is not None and last_run_at >= due
    ran_today = (
        last_scheduled_at is not None and last_scheduled_at.astimezone(tz).date() == due.date()
    )
    if covered or ran_today:
        due += timedelta(days=1)
    return due


async def last_runs_requested_at(conn: Connection) -> tuple[datetime | None, datetime | None]:
    """When the last run was requested, and when the last scheduled one was."""
    row = await fetch_one(
        conn,
        """
        SELECT max(requested_at) AS any_run,
               max(requested_at) FILTER (WHERE trigger = 'schedule') AS scheduled_run
        FROM collection_runs
        """,
    )
    return row["any_run"], row["scheduled_run"]


async def request_run(conn: Connection, trigger: str, now: datetime) -> dict[str, Any]:
    """Request a run, or return the one already requested or running."""
    active = await fetch_one(
        conn,
        f"""
        SELECT {RUN_COLUMNS} FROM collection_runs
        WHERE status IN ('requested', 'running')
        ORDER BY id LIMIT 1
        """,
    )
    if active is not None:
        return active
    return await fetch_one(
        conn,
        f"""
        INSERT INTO collection_runs (trigger, status, requested_at)
        VALUES (:trigger, 'requested', :now)
        RETURNING {RUN_COLUMNS}
        """,
        {"trigger": trigger, "now": now},
    )


async def claim_next_run(conn: Connection, now: datetime) -> int | None:
    row = await fetch_one(
        conn,
        """
        UPDATE collection_runs SET status = 'running', started_at = :now
        WHERE id = (
            SELECT id FROM collection_runs WHERE status = 'requested'
            ORDER BY id LIMIT 1 FOR UPDATE SKIP LOCKED
        )
        RETURNING id
        """,
        {"now": now},
    )
    return row and row["id"]


async def fail_interrupted_runs(conn: Connection, now: datetime) -> None:
    """Runs left `running` by a worker that died will never finish."""
    await execute(
        conn,
        """
        UPDATE collection_runs
        SET status = 'failed', finished_at = :now, stats = '{"error": "worker interrupted"}'
        WHERE status = 'running'
        """,
        {"now": now},
    )
