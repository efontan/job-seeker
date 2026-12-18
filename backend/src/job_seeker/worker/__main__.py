"""Background worker: schedules the daily Collection Run and executes requested runs."""

import asyncio
import contextlib
import logging
import signal
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import httpx

from job_seeker.collection.runs import (
    claim_next_run,
    fail_interrupted_runs,
    last_runs_requested_at,
    next_scheduled_run,
    request_run,
)
from job_seeker.collection.service import CollectionService
from job_seeker.config import Settings
from job_seeker.db import Database, create_database, fetch_one
from job_seeker.events import OutboxPublisher
from job_seeker.sources import default_adapters

logger = logging.getLogger("job_seeker.worker")


def _now() -> datetime:
    return datetime.now(UTC)


async def tick(
    settings: Settings,
    db: Database,
    service: CollectionService,
) -> None:
    async with db.connection() as conn:
        last_run_at, last_scheduled_at = await last_runs_requested_at(conn)
        owner_settings = await fetch_one(conn, "SELECT collection_time FROM settings")
        due = next_scheduled_run(
            last_run_at,
            last_scheduled_at,
            _now(),
            ZoneInfo(settings.collection_timezone),
            owner_settings["collection_time"],
        )
        if _now() >= due:
            run = await request_run(conn, "schedule", _now())
            logger.info("daily collection run due; run %s requested", run["id"])
    async with db.connection() as conn:
        run_id = await claim_next_run(conn, _now())
    if run_id is not None:
        await service.run(run_id)


async def run(settings: Settings) -> None:
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop.set)

    async with (
        create_database(settings.database_url) as db,
        httpx.AsyncClient(timeout=30, follow_redirects=True) as client,
    ):
        async with db.connection() as conn:
            await fail_interrupted_runs(conn, _now())
        service = CollectionService(db, client, default_adapters(), OutboxPublisher())
        logger.info("worker started")
        while not stop.is_set():
            try:
                await tick(settings, db, service)
            except Exception:
                logger.exception("worker tick failed")
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(stop.wait(), settings.worker_poll_seconds)
    logger.info("worker stopped")


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    asyncio.run(run(Settings()))
