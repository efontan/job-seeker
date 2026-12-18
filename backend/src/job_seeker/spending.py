"""What models cost, and the daily spend cap.

Every billed model call is written here. The cap needs no state of its own: model work is
paused while today's calls add up to the cap, so it resumes by itself the next day, or as
soon as the owner raises the cap.
"""

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta, tzinfo
from decimal import Decimal

from job_seeker.db import Database, execute, fetch_one

logger = logging.getLogger(__name__)


class SpendCapReached(Exception):
    def __init__(self, cap_usd: Decimal) -> None:
        super().__init__(
            f"The daily spend cap of ${cap_usd} is reached. Model work resumes tomorrow, "
            "or when you raise the cap in Settings."
        )


@dataclass(frozen=True)
class Spending:
    today_usd: Decimal
    cap_usd: Decimal
    resets_at: datetime

    @property
    def paused(self) -> bool:
        return self.today_usd >= self.cap_usd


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
        today = self._clock().astimezone(self._tz).date()
        starts = datetime.combine(today, time.min, tzinfo=self._tz)
        async with self._db.begin() as conn:
            row = await fetch_one(
                conn,
                """
                SELECT daily_spend_cap_usd AS cap, (
                    SELECT coalesce(sum(cost_usd), 0) FROM model_calls
                    WHERE created_at >= :starts
                ) AS spent
                FROM settings
                """,
                {"starts": starts},
            )
        return Spending(row["spent"], row["cap"], starts + timedelta(days=1))

    async def require_budget(self) -> None:
        """Raise SpendCapReached when no more model calls are allowed today. Calls already
        in flight still finish, so a day can end slightly over the cap."""
        spending = await self.today()
        if spending.paused:
            raise SpendCapReached(spending.cap_usd)

    async def record(
        self,
        *,
        operation: str,
        model: str,
        input_tokens: int,
        output_tokens: int,
        cost_usd: Decimal | None,
    ) -> None:
        if cost_usd is None:
            logger.warning(
                "no cost known for a %s call to %s; the cap ignores it", operation, model
            )
        async with self._db.begin() as conn:
            await execute(
                conn,
                """
                INSERT INTO model_calls
                    (operation, model, input_tokens, output_tokens, cost_usd, created_at)
                VALUES (:operation, :model, :input_tokens, :output_tokens, :cost_usd, :created_at)
                """,
                {
                    "operation": operation,
                    "model": model,
                    "input_tokens": input_tokens,
                    "output_tokens": output_tokens,
                    "cost_usd": cost_usd,
                    "created_at": self._clock(),
                },
            )
