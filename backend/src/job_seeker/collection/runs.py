"""Requesting, scheduling and claiming Collection Runs. The API requests runs; the
worker schedules the daily one and executes whatever is requested."""

from datetime import datetime, time, timedelta, tzinfo

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from job_seeker.models import CollectionRun

ACTIVE = ("requested", "running")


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


async def last_run_requested_at(
    session: AsyncSession, trigger: str | None = None
) -> datetime | None:
    query = select(func.max(CollectionRun.requested_at))
    if trigger is not None:
        query = query.where(CollectionRun.trigger == trigger)
    return await session.scalar(query)


async def request_run(session: AsyncSession, trigger: str, now: datetime) -> CollectionRun:
    """Request a run, or return the one already requested or running."""
    active = await session.scalar(
        select(CollectionRun).where(CollectionRun.status.in_(ACTIVE)).order_by(CollectionRun.id)
    )
    if active is not None:
        return active
    run = CollectionRun(trigger=trigger, status="requested", requested_at=now)
    session.add(run)
    await session.flush()
    return run


async def claim_next_run(session: AsyncSession, now: datetime) -> int | None:
    next_requested = (
        select(CollectionRun.id)
        .where(CollectionRun.status == "requested")
        .order_by(CollectionRun.id)
        .limit(1)
        .with_for_update(skip_locked=True)
        .scalar_subquery()
    )
    return await session.scalar(
        update(CollectionRun)
        .where(CollectionRun.id == next_requested)
        .values(status="running", started_at=now)
        .returning(CollectionRun.id)
    )


async def fail_interrupted_runs(session: AsyncSession, now: datetime) -> None:
    """Runs left `running` by a worker that died will never finish."""
    await session.execute(
        update(CollectionRun)
        .where(CollectionRun.status == "running")
        .values(status="failed", finished_at=now, stats={"error": "worker interrupted"})
    )
