"""The Notifier: announces matches and operational alerts in the New Jobs topic.

Matches are first queued in `match_notifications`, in the same transaction that consumes
their events, and then sent one by one. So an outage only makes them wait, and the queue
remembers which Jobs were announced. If it is not known whether Telegram got a message, it
is sent again: a repeated match is better than a missed one.
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable, Sequence
from datetime import UTC, datetime, timedelta

from job_seeker.config import TelegramConfig
from job_seeker.db import Connection, Database
from job_seeker.events import CollectionRunFinished, JobEvaluated, OutboxConsumer, SpendCapHit
from job_seeker.notifications import messages, queries
from job_seeker.telegram import TelegramClient, TelegramRejected, TelegramUnavailable

logger = logging.getLogger(__name__)

# Telegram accepts 20 messages per minute in a group.
SECONDS_BETWEEN_MESSAGES = 3.1
REJECTED_WAIT = timedelta(hours=1)


class Notifier:
    def __init__(
        self,
        db: Database,
        telegram: TelegramClient,
        config: TelegramConfig,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        pause: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._db = db
        self._telegram = telegram
        self._config = config
        self._clock = clock
        self._pause = pause
        # What happened before Telegram was first connected is not news.
        self._evaluated = OutboxConsumer(db, "match_notifications", JobEvaluated, from_now=True)
        self._runs = OutboxConsumer(db, "run_alerts", CollectionRunFinished, from_now=True)
        self._caps = OutboxConsumer(db, "spend_cap_alerts", SpendCapHit, from_now=True)
        self._not_before = datetime.min.replace(tzinfo=UTC)

    async def retry_now(self) -> None:
        async with self._db.begin() as conn:
            await queries.retry_now(conn)

    async def run_pending(self) -> None:
        """Send everything there is to tell, or as much as Telegram takes."""
        await self._evaluated.consume(_queue_matches)
        if self._clock() < self._not_before:
            return
        try:
            await self._send_alerts()
            await self._send_matches()
        except TelegramUnavailable as exc:
            logger.warning("notifications wait: %s", exc)
            self._not_before = self._clock() + timedelta(seconds=exc.retry_after)

    async def _send_alerts(self) -> None:
        # Each batch is one message, so a failure never repeats part of it.
        async def tell_runs(_: Connection, events: Sequence[CollectionRunFinished]) -> None:
            if text := messages.failed_runs_message(events):
                await self._send(text)

        async def tell_cap(_: Connection, events: Sequence[SpendCapHit]) -> None:
            await self._send(messages.spend_cap_message(events))

        try:
            await self._runs.consume(tell_runs)
            await self._caps.consume(tell_cap)
        except TelegramRejected as exc:
            logger.warning("alerts wait: %s", exc)

    async def _send_matches(self) -> None:
        while True:
            async with self._db.begin() as conn:
                job = await queries.next_unsent(conn, self._clock())
            if job is None:
                return
            try:
                await self._send(messages.match_message(job), messages.match_buttons(job["id"]))
            except TelegramRejected as exc:
                logger.warning("Match Notification of Job %s waits: %s", job["id"], exc)
                async with self._db.begin() as conn:
                    await queries.postpone(conn, job["id"], self._clock() + REJECTED_WAIT)
            else:
                async with self._db.begin() as conn:
                    await queries.mark_sent(conn, job["id"], self._clock())
            await self._pause(SECONDS_BETWEEN_MESSAGES)

    async def _send(self, text: str, buttons: messages.Buttons = ()) -> None:
        config = self._config
        await self._telegram.send_message(config.chat_id, config.new_jobs_topic_id, text, buttons)


async def _queue_matches(conn: Connection, events: Sequence[JobEvaluated]) -> None:
    await queries.queue_matches(conn, [event.job_id for event in events])
