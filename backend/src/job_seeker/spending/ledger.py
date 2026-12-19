"""What models cost, and the daily spend cap.

A call first reserves the most it can cost, and is refused when that does not fit under the
cap; the real cost replaces the reservation once known. So the cap holds with calls running
at the same time, in any process, and a call whose cost is never learned counts in full.

The cap needs no state of its own: model work is paused while today's calls add up to it, so
it resumes by itself the next day, or as soon as the owner raises the cap.
"""

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta, tzinfo
from decimal import Decimal

from job_seeker.db import Connection, Database
from job_seeker.events import EventPublisher, SpendCapHit
from job_seeker.spending import queries

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Spending:
    today_usd: Decimal
    cap_usd: Decimal
    resets_at: datetime

    @property
    def paused(self) -> bool:
        return self.today_usd >= self.cap_usd


class SpendCapReached(Exception):
    def __init__(self, spending: Spending, max_cost_usd: Decimal) -> None:
        self.spending = spending
        super().__init__(
            f"The daily spend cap of ${spending.cap_usd} has no room for this: "
            f"${spending.today_usd:.4f} is spent and it could cost up to ${max_cost_usd:.4f}. "
            "Wait until tomorrow or raise the cap in Settings."
        )


def start_of_day(now: datetime, tz: tzinfo) -> datetime:
    """When the day that limits apply to began."""
    return datetime.combine(now.astimezone(tz).date(), time.min, tzinfo=tz)


class SpendLedger:
    def __init__(
        self,
        db: Database,
        publisher: EventPublisher,
        tz: tzinfo,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._db = db
        self._publisher = publisher
        self._tz = tz
        self._clock = clock

    async def today(self) -> Spending:
        async with self._db.begin() as conn:
            return await self._today(conn)

    async def _today(self, conn: Connection, *, lock: bool = False) -> Spending:
        starts = start_of_day(self._clock(), self._tz)
        # Two statements: the sum must be read after the lock is held, to see the
        # reservations of whoever held it before.
        cap = await queries.read_cap(conn, lock=lock)
        spent = await queries.spent_since(conn, starts)
        return Spending(spent, cap, starts + timedelta(days=1))

    async def reserve(self, *, operation: str, model: str, max_cost_usd: Decimal) -> int:
        """Count a call at the most it can cost, before making it. Returns its id, to settle
        or release it. Raises SpendCapReached when it does not fit under the cap, whatever the
        call is for, and tells so once a day."""
        async with self._db.begin() as conn:
            spending = await self._today(conn, lock=True)
            if not spending.paused and spending.today_usd + max_cost_usd <= spending.cap_usd:
                return await queries.add_call(
                    conn, operation=operation, model=model, cost_usd=max_cost_usd, now=self._clock()
                )
            if await queries.mark_cap_reached(conn, self._clock().astimezone(self._tz).date()):
                event = SpendCapHit(f"{spending.cap_usd:.2f}", f"{spending.today_usd:.2f}")
                await self._publisher.publish(conn, event)
        # Once what was told is committed.
        raise SpendCapReached(spending, max_cost_usd)

    async def settle(
        self, call_id: int, *, input_tokens: int, output_tokens: int, cost_usd: Decimal | None
    ) -> None:
        """Record what an answered call really cost. An unknown cost keeps the reservation."""
        if cost_usd is None:
            logger.warning("model call %s reported no cost; counting the most possible", call_id)
        async with self._db.begin() as conn:
            await queries.settle_call(
                conn,
                call_id,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                cost_usd=cost_usd,
            )

    async def release(self, call_id: int) -> None:
        """Forget a call that was certainly not billed."""
        async with self._db.begin() as conn:
            await queries.delete_call(conn, call_id)
