"""Background worker: schedules the daily Collection Run, executes requested runs, has Jobs
triaged and evaluated, notifies matches on Telegram and answers the owner there."""

import asyncio
import contextlib
import logging
import signal
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import httpx

from job_seeker.agent.openrouter_agent import create_agent
from job_seeker.app_settings.queries import read_settings
from job_seeker.assessment.queries import retry_now
from job_seeker.assessment.service import AssessmentService
from job_seeker.channels.telegram import AskTopic
from job_seeker.collection.queries import claim_next_run, last_runs_requested_at
from job_seeker.collection.runs import fail_interrupted_runs, next_scheduled_run, request_run
from job_seeker.collection.service import CollectionService
from job_seeker.config import Settings
from job_seeker.conversations import Conversations
from job_seeker.db import Database, create_database
from job_seeker.events import (
    CollectionRunFinished,
    JobCollected,
    JobEvaluated,
    OutboxConsumer,
    OutboxPublisher,
    SpendCapHit,
    wake_on_events,
)
from job_seeker.jobs.embeddings import JobEmbedder
from job_seeker.manual_jobs import PageReader
from job_seeker.notifications.buttons import MatchButtons
from job_seeker.notifications.service import Notifier
from job_seeker.sources import default_adapters
from job_seeker.spending import SpendLedger
from job_seeker.telegram import TelegramClient, UpdateListener

logger = logging.getLogger("job_seeker.worker")


def _now() -> datetime:
    return datetime.now(UTC)


async def tick(
    settings: Settings,
    db: Database,
    service: CollectionService,
) -> None:
    async with db.begin() as conn:
        # Runs happen one at a time, here. One still running was cut short, by a restart or an
        # error, and would keep new ones from being requested.
        await fail_interrupted_runs(conn, OutboxPublisher(), _now())
        last_run_at, last_scheduled_at = await last_runs_requested_at(conn)
        owner_settings = await read_settings(conn)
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
    async with db.begin() as conn:
        run_id = await claim_next_run(conn, _now())
    if run_id is not None:
        await service.run(run_id)


async def _repeat(
    work: Callable[[], Awaitable[None]], wake: asyncio.Event, poll_seconds: float
) -> None:
    """Do `work` now, and again whenever `wake` is set or `poll_seconds` pass."""
    while True:
        wake.clear()
        try:
            await work()
        except Exception:
            logger.exception("worker task failed")
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(wake.wait(), poll_seconds)


async def run(settings: Settings) -> None:
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop.set)

    db = create_database(settings.database_url)
    async with db.begin() as conn:
        await retry_now(conn)  # the API key may be new
    tz = ZoneInfo(settings.collection_timezone)
    ledger = SpendLedger(db, OutboxPublisher(), tz)
    agent = create_agent(db, ledger, settings.openrouter_api_key)
    assessments = AssessmentService(
        db, agent, OutboxPublisher(), OutboxConsumer(db, "triage", JobCollected), tz
    )

    async with httpx.AsyncClient(timeout=30, follow_redirects=True) as client:
        service = CollectionService(db, client, default_adapters(), OutboxPublisher())
        to_assess, to_notify, to_embed = asyncio.Event(), asyncio.Event(), asyncio.Event()
        poll = settings.worker_poll_seconds
        # Apart, so a long Collection Run, a long queue of Jobs and a slow Telegram don't hold
        # each other up.
        work = [
            _repeat(lambda: tick(settings, db, service), asyncio.Event(), poll),
            _repeat(assessments.run_pending, to_assess, poll),
            _repeat(JobEmbedder(db, agent).run_pending, to_embed, poll),
            wake_on_events(settings.database_url, to_assess, to_notify, to_embed),
        ]
        if settings.telegram:
            telegram = TelegramClient(client, settings.telegram.bot_token)
            # What happened before Telegram was first connected is not news.
            notifier = Notifier(
                db,
                telegram,
                settings.telegram,
                OutboxConsumer(db, "match_notifications", JobEvaluated, from_now=True),
                OutboxConsumer(db, "run_alerts", CollectionRunFinished, from_now=True),
                OutboxConsumer(db, "spend_cap_alerts", SpendCapHit, from_now=True),
            )
            await notifier.retry_now()  # the settings may be new
            handlers = {"callback_query": MatchButtons(db, telegram, settings.telegram).handle}
            if settings.telegram.ask_topic_id:
                conversations = Conversations(db, agent, PageReader(), OutboxPublisher(), tz)
                ask = AskTopic(telegram, settings.telegram, conversations)
                handlers["message"] = ask.receive
                work.append(ask.answer())
            else:
                logger.info("the Agent does not listen on Telegram; not set: TELEGRAM_ASK_TOPIC_ID")
            work += [
                _repeat(notifier.run_pending, to_notify, poll),
                UpdateListener(telegram, handlers).listen(),
            ]
        else:
            missing = ", ".join(settings.missing_for_telegram)
            logger.info("notifications are off; not set: %s", missing)
        tasks = [asyncio.create_task(task) for task in work]
        logger.info("worker started")
        stopping = asyncio.create_task(stop.wait())
        # None of the tasks ends by itself; one that does has failed, and so has the worker.
        await asyncio.wait([stopping, *tasks], return_when=asyncio.FIRST_COMPLETED)
        failed = [task for task in tasks if task.done()]
        for task in [stopping, *tasks]:
            task.cancel()
        await asyncio.gather(stopping, *tasks, return_exceptions=True)
    await db.dispose()
    for task in failed:
        task.result()
    logger.info("worker stopped")


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    # It logs the URL of every request, and Telegram's have the bot's token in them.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    asyncio.run(run(Settings()))
