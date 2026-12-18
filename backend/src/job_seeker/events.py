"""Domain events (ADR 0004).

Producers depend only on `EventPublisher` and the event dataclasses. The Postgres outbox
is one implementation: events are written in the producer's transaction, so they are
published if and only if the change that caused them commits. Consumers arrive with the
first one that needs them (Phase 4).
"""

from dataclasses import asdict, dataclass
from typing import Protocol

from psycopg.types.json import Jsonb

from job_seeker.db import Connection, execute

NOTIFY_CHANNEL = "events"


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


class EventPublisher(Protocol):
    async def publish(self, conn: Connection, event: DomainEvent) -> None:
        """Publish `event` as part of the transaction open on `conn`."""
        ...


class OutboxPublisher:
    async def publish(self, conn: Connection, event: DomainEvent) -> None:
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
