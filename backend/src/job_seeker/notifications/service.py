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
from job_seeker.events import CollectionRunFinished, EventConsumer, JobEvaluated, SpendCapHit
from job_seeker.notifications import messages, queries
from job_seeker.telegram import TelegramClient, TelegramRejected, TelegramUnavailable

logger = logging.getLogger(__name__)

# Telegram accepts 20 messages per minute in a group.
SECONDS_BETWEEN_MESSAGES = 3.1
REJECTED_WAIT = timedelta(hours=1)
# After each failure in a row the wait doubles. It matters most when Telegram gets messages but
# its answers do not arrive, since each attempt repeats one.
FIRST_WAIT_SECONDS = 15
LAST_WAIT_SECONDS = 900


class Notifier:
    def __init__(
        self,
        db: Database,
        telegram: TelegramClient,
        config: TelegramConfig,
        evaluated: EventConsumer[JobEvaluated],
        runs: EventConsumer[CollectionRunFinished],
        caps: EventConsumer[SpendCapHit],
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        pause: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._db = db
        self._telegram = telegram
        self._config = config
        self._clock = clock
        self._pause = pause
        self._evaluated = evaluated
        self._runs = runs
        self._caps = caps
        self._failures = 0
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
            wait = min(FIRST_WAIT_SECONDS * 2 ** min(self._failures, 10), LAST_WAIT_SECONDS)
            self._failures += 1
            self._not_before = self._clock() + timedelta(seconds=max(wait, exc.retry_after))

    async def _send_alerts(self) -> None:
        # Each batch is one message, so a failure never repeats part of it.
        async def tell_runs(_: Connection, events: Sequence[CollectionRunFinished]) -> None:
            if text := messages.failed_runs_message(events):
                await self._send(text)

        async def tell_cap(_: Connection, events: Sequence[SpendCapHit]) -> None:
            await self._send(messages.spend_cap_message(events))

        for alerts, tell in ((self._runs, tell_runs), (self._caps, tell_cap)):
            try:
                await alerts.consume(tell)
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
        self._failures = 0


async def _queue_matches(conn: Connection, events: Sequence[JobEvaluated]) -> None:
    await queries.queue_matches(conn, [event.job_id for event in events])
