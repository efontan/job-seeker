"""Background worker: schedules the daily Collection Run and executes requested runs."""

import asyncio
import contextlib
import logging
import signal
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import httpx
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from job_seeker.collection.runs import (
    claim_next_run,
    fail_interrupted_runs,
    last_run_requested_at,
    next_scheduled_run,
    request_run,
)
from job_seeker.collection.service import CollectionService
from job_seeker.config import Settings
from job_seeker.db import create_engine, create_session_factory
from job_seeker.events import OutboxPublisher
from job_seeker.models import AppSettings
from job_seeker.sources import default_adapters

logger = logging.getLogger("job_seeker.worker")


def _now() -> datetime:
    return datetime.now(UTC)


async def tick(
    settings: Settings,
    session_factory: async_sessionmaker[AsyncSession],
    service: CollectionService,
) -> None:
    async with session_factory() as session, session.begin():
        due = next_scheduled_run(
            await last_run_requested_at(session),
            await last_run_requested_at(session, "schedule"),
            _now(),
            ZoneInfo(settings.collection_timezone),
            (await session.get_one(AppSettings, 1)).collection_time,
        )
        if _now() >= due:
            run = await request_run(session, "schedule", _now())
            logger.info("daily collection run due; run %s requested", run.id)
    async with session_factory() as session, session.begin():
        run_id = await claim_next_run(session, _now())
    if run_id is not None:
        await service.run(run_id)


async def run(settings: Settings) -> None:
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop.set)

    engine = create_engine(settings.database_url)
    session_factory = create_session_factory(engine)
    async with session_factory() as session, session.begin():
        await fail_interrupted_runs(session, _now())

    async with httpx.AsyncClient(timeout=30, follow_redirects=True) as client:
        service = CollectionService(session_factory, client, default_adapters(), OutboxPublisher())
        logger.info("worker started")
        while not stop.is_set():
            try:
                await tick(settings, session_factory, service)
            except Exception:
                logger.exception("worker tick failed")
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(stop.wait(), settings.worker_poll_seconds)
    await engine.dispose()
    logger.info("worker stopped")


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    asyncio.run(run(Settings()))
