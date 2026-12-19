"""Domain events (ADR 0004).

Producers depend only on `EventPublisher` and the event dataclasses, and consumers on
`EventConsumer`. The Postgres outbox is one implementation: events are written in the
producer's transaction, so they are published if and only if the change that caused them
commits.
"""

import asyncio
import contextlib
import logging
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import asdict, dataclass
from typing import Protocol

import psycopg
from psycopg.types.json import Jsonb
from sqlalchemy import make_url

from job_seeker.db import Connection, Database, execute, fetch_all, fetch_one

logger = logging.getLogger(__name__)

NOTIFY_CHANNEL = "events"
# Advisory lock held from publishing until commit.
PUBLISH_LOCK = 4_001
CONSUME_BATCH = 500
RECONNECT_SECONDS = 10


@dataclass(frozen=True)
class DomainEvent:
    @property
    def type(self) -> str:
        return type(self).__name__


@dataclass(frozen=True)
class JobCollected(DomainEvent):
    job_id: int


@dataclass(frozen=True)
class JobClosed(DomainEvent):
    job_id: int


@dataclass(frozen=True)
class CollectionRunFinished(DomainEvent):
    run_id: int
    status: str


@dataclass(frozen=True)
class JobEvaluated(DomainEvent):
    job_id: int


class EventPublisher(Protocol):
    async def publish(self, conn: Connection, event: DomainEvent) -> None:
        """Publish `event` as part of the transaction open on `conn`."""
        ...


type EventHandler[Event] = Callable[[Connection, Sequence[Event]], Awaitable[None]]


class EventConsumer[Event: DomainEvent](Protocol):
    async def consume(self, handler: EventHandler[Event]) -> None:
        """Hand every event not consumed yet to `handler`, oldest first, in batches. A batch
        counts as consumed when the transaction it is handled in commits."""
        ...


class OutboxPublisher:
    async def publish(self, conn: Connection, event: DomainEvent) -> None:
        # Publishers take turns, so events commit in the order of their ids. Otherwise a
        # consumer could move past an id that is not visible yet, and never see that event.
        await execute(conn, "SELECT pg_advisory_xact_lock(:lock)", {"lock": PUBLISH_LOCK})
        await execute(
            conn,
            "INSERT INTO events (type, payload) VALUES (:type, :payload)",
            {"type": event.type, "payload": Jsonb(asdict(event))},
        )
        # Delivered by Postgres at commit; wakes consumers without polling delay.
        await execute(
            conn,
            "SELECT pg_notify(:channel, :type)",
            {"channel": NOTIFY_CHANNEL, "type": event.type},
        )


class OutboxConsumer[Event: DomainEvent]:
    """Reads one type of event from the outbox, from where it left off under `name`."""

    def __init__(self, db: Database, name: str, event_type: type[Event]) -> None:
        self._db = db
        self._name = name
        self._event_type = event_type

    async def consume(self, handler: EventHandler[Event]) -> None:
        while await self._consume_batch(handler):
            pass

    async def _consume_batch(self, handler: EventHandler[Event]) -> int:
        async with self._db.begin() as conn:
            await execute(
                conn,
                "INSERT INTO event_consumers (name) VALUES (:name) ON CONFLICT DO NOTHING",
                {"name": self._name},
            )
            consumer = await fetch_one(
                conn,
                "SELECT position FROM event_consumers WHERE name = :name FOR UPDATE",
                {"name": self._name},
            )
            rows = await fetch_all(
                conn,
                """
                SELECT id, payload FROM events
                WHERE id > :position AND type = :type ORDER BY id LIMIT :limit
                """,
                {
                    "position": consumer["position"],
                    "type": self._event_type.__name__,
                    "limit": CONSUME_BATCH,
                },
            )
            if rows:
                await handler(conn, [self._event_type(**row["payload"]) for row in rows])
                await execute(
                    conn,
                    "UPDATE event_consumers SET position = :position WHERE name = :name",
                    {"position": rows[-1]["id"], "name": self._name},
                )
        return len(rows)


async def wake_on_events(database_url: str, wake: asyncio.Event) -> None:
    """Set `wake` whenever an event is published, until cancelled. Only a shortcut: while the
    connection is down, consumers still find their events when they next look."""
    url = make_url(database_url).set(drivername="postgresql")
    while True:
        with contextlib.suppress(psycopg.OperationalError):
            async with await psycopg.AsyncConnection.connect(
                url.render_as_string(hide_password=False), autocommit=True, connect_timeout=5
            ) as conn:
                await conn.execute(f"LISTEN {NOTIFY_CHANNEL}")
                wake.set()  # for what was published while not listening
                async for _ in conn.notifies():
                    wake.set()
        logger.warning("not listening for events; reconnecting")
        await asyncio.sleep(RECONNECT_SECONDS)
