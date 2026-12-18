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

from job_seeker.db import Connection, Database, execute, fetch_one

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
        super().__init__(
            f"The daily spend cap of ${spending.cap_usd} has no room for this: "
            f"${spending.today_usd:.4f} is spent and it could cost up to ${max_cost_usd:.4f}. "
            "Wait until tomorrow or raise the cap in Settings."
        )


class SpendLedger:
    def __init__(
        self,
        db: Database,
        tz: tzinfo,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._db = db
        self._tz = tz
        self._clock = clock

    async def today(self) -> Spending:
        async with self._db.begin() as conn:
            return await self._today(conn)

    async def _today(self, conn: Connection, *, lock: bool = False) -> Spending:
        today = self._clock().astimezone(self._tz).date()
        starts = datetime.combine(today, time.min, tzinfo=self._tz)
        # Two statements: the sum must be read after the lock is held, to see the
        # reservations of whoever held it before.
        settings = await fetch_one(
            conn, f"SELECT daily_spend_cap_usd FROM settings {'FOR UPDATE' if lock else ''}"
        )
        calls = await fetch_one(
            conn,
            """
            SELECT coalesce(sum(cost_usd), 0) AS spent FROM model_calls
            WHERE created_at >= :starts
            """,
            {"starts": starts},
        )
        return Spending(calls["spent"], settings["daily_spend_cap_usd"], starts + timedelta(days=1))

    async def reserve(self, *, operation: str, model: str, max_cost_usd: Decimal) -> int:
        """Count a call at the most it can cost, before making it. Returns its id, to settle
        or release it. Raises SpendCapReached when it does not fit under the cap."""
        async with self._db.begin() as conn:
            spending = await self._today(conn, lock=True)
            if spending.paused or spending.today_usd + max_cost_usd > spending.cap_usd:
                raise SpendCapReached(spending, max_cost_usd)
            call = await fetch_one(
                conn,
                """
                INSERT INTO model_calls (operation, model, cost_usd, created_at)
                VALUES (:operation, :model, :max_cost_usd, :now)
                RETURNING id
                """,
                {
                    "operation": operation,
                    "model": model,
                    "max_cost_usd": max_cost_usd,
                    "now": self._clock(),
                },
            )
        return call["id"]

    async def settle(
        self, call_id: int, *, input_tokens: int, output_tokens: int, cost_usd: Decimal | None
    ) -> None:
        """Record what an answered call really cost. An unknown cost keeps the reservation."""
        if cost_usd is None:
            logger.warning("model call %s reported no cost; counting the most possible", call_id)
        async with self._db.begin() as conn:
            await execute(
                conn,
                """
                UPDATE model_calls
                SET input_tokens = :input_tokens, output_tokens = :output_tokens,
                    cost_usd = coalesce(CAST(:cost_usd AS numeric), cost_usd)
                WHERE id = :call_id
                """,
                {
                    "input_tokens": input_tokens,
                    "output_tokens": output_tokens,
                    "cost_usd": cost_usd,
                    "call_id": call_id,
                },
            )

    async def release(self, call_id: int) -> None:
        """Forget a call that was certainly not billed."""
        async with self._db.begin() as conn:
            await execute(conn, "DELETE FROM model_calls WHERE id = :call_id", {"call_id": call_id})
