"""Requesting and scheduling Collection Runs. The API requests runs; the
worker schedules the daily one and executes whatever is requested."""

from datetime import datetime, time, timedelta, tzinfo
from typing import Any

from job_seeker.collection import queries
from job_seeker.db import Connection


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


async def request_run(conn: Connection, trigger: str, now: datetime) -> dict[str, Any]:
    """Request a run, or return the one already requested or running."""
    return await queries.active_run(conn) or await queries.add_run(conn, trigger, now)
