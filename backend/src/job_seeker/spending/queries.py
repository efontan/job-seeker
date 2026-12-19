"""Queries over Model Calls and the spend cap."""

from datetime import date, datetime
from decimal import Decimal
from typing import Any

from job_seeker.db import Connection, execute, fetch_all, fetch_one


async def read_cap(conn: Connection, *, lock: bool = False) -> Decimal:
    """`lock` makes other transactions that lock it wait until this one ends."""
    settings = await fetch_one(
        conn, f"SELECT daily_spend_cap_usd FROM settings {'FOR UPDATE' if lock else ''}"
    )
    return settings["daily_spend_cap_usd"]


async def mark_cap_reached(conn: Connection, day: date) -> bool:
    """False if it was already marked as reached that day."""
    result = await execute(
        conn,
        """
        UPDATE settings SET spend_cap_reached_on = :day
        WHERE spend_cap_reached_on IS DISTINCT FROM CAST(:day AS date)
        """,
        {"day": day},
    )
    return result.rowcount > 0


async def spent_since(conn: Connection, starts: datetime) -> Decimal:
    calls = await fetch_one(
        conn,
        """
        SELECT coalesce(sum(cost_usd), 0) AS spent FROM model_calls
        WHERE created_at >= :starts
        """,
        {"starts": starts},
    )
    return calls["spent"]


async def count_calls_since(conn: Connection, operation: str, starts: datetime) -> int:
    calls = await fetch_one(
        conn,
        """
        SELECT count(*) AS made FROM model_calls
        WHERE operation = :operation AND created_at >= :starts
        """,
        {"operation": operation, "starts": starts},
    )
    return calls["made"]


async def add_call(
    conn: Connection,
    *,
    operation: str,
    model: str,
    cost_usd: Decimal,
    job_id: int | None,
    now: datetime,
) -> int:
    call = await fetch_one(
        conn,
        """
        INSERT INTO model_calls (operation, model, cost_usd, job_id, created_at)
        VALUES (:operation, :model, :cost_usd, :job_id, :now)
        RETURNING id
        """,
        {
            "operation": operation,
            "model": model,
            "cost_usd": cost_usd,
            "job_id": job_id,
            "now": now,
        },
    )
    return call["id"]


async def settle_call(
    conn: Connection,
    call_id: int,
    *,
    input_tokens: int,
    output_tokens: int,
    cost_usd: Decimal | None,
    cached_tokens: int,
    reasoning_tokens: int,
) -> None:
    """A cost of None keeps the one the call has, which stays unconfirmed."""
    await execute(
        conn,
        """
        UPDATE model_calls
        SET input_tokens = :input_tokens, output_tokens = :output_tokens,
            cached_tokens = :cached_tokens, reasoning_tokens = :reasoning_tokens,
            cost_usd = coalesce(CAST(:cost_usd AS numeric), cost_usd),
            cost_confirmed = CAST(:cost_usd AS numeric) IS NOT NULL
        WHERE id = :call_id
        """,
        {
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "cost_usd": cost_usd,
            "cached_tokens": cached_tokens,
            "reasoning_tokens": reasoning_tokens,
            "call_id": call_id,
        },
    )


async def delete_call(conn: Connection, call_id: int) -> None:
    await execute(conn, "DELETE FROM model_calls WHERE id = :call_id", {"call_id": call_id})


async def latest_calls(conn: Connection) -> list[dict[str, Any]]:
    return await fetch_all(
        conn,
        """
        SELECT id, operation, model, input_tokens, output_tokens,
               CAST(cost_usd AS float8) AS cost_usd, created_at
        FROM model_calls ORDER BY id DESC LIMIT 20
        """,
    )
