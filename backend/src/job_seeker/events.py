"""Domain events (ADR 0004).

Producers depend only on `EventPublisher` and the event dataclasses. The Postgres outbox
is one implementation: events are written in the producer's transaction, so they are
published if and only if the change that caused them commits. Consumers arrive with the
first one that needs them (Phase 4).
"""

from dataclasses import asdict, dataclass
from typing import Protocol

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from job_seeker.models import Event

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
    async def publish(self, session: AsyncSession, event: DomainEvent) -> None:
        """Publish `event` as part of the unit of work in `session`."""
        ...


class OutboxPublisher:
    async def publish(self, session: AsyncSession, event: DomainEvent) -> None:
        session.add(Event(type=event.type, payload=asdict(event)))
        # Delivered by Postgres at commit; wakes consumers without polling delay.
        await session.execute(
            text("SELECT pg_notify(:channel, :type)"),
            {"channel": NOTIFY_CHANNEL, "type": event.type},
        )
