"""Postgres access: SQLAlchemy's engine and connection pool, running plain SQL (ADR 0006).

`async with db.begin() as conn:` takes a connection from the pool for one transaction: it
commits on success and rolls back on an exception. Parameters are named, as in `:job_id`.
Cast them with CAST(:x AS int), since text() misreads `:x::int`.
"""

from collections.abc import Mapping, Sequence
from typing import Any

from sqlalchemy import CursorResult, text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, create_async_engine

type Database = AsyncEngine
type Connection = AsyncConnection
type Params = Mapping[str, Any]


def create_database(database_url: str) -> Database:
    """The engine and its pool. It connects on first use; `dispose()` it when done."""
    return create_async_engine(
        database_url,
        pool_size=5,
        max_overflow=5,
        pool_timeout=10,
        # Replace connections broken by a database restart before using them.
        pool_pre_ping=True,
        connect_args={"connect_timeout": 5},
    )


async def execute(conn: Connection, sql: str, params: Params | None = None) -> CursorResult:
    return await conn.execute(text(sql), params)


async def execute_many(conn: Connection, sql: str, rows: Sequence[Params]) -> None:
    """Run `sql` once per row, in one batch."""
    if rows:
        await conn.execute(text(sql), rows)


async def fetch_one(
    conn: Connection, sql: str, params: Params | None = None
) -> dict[str, Any] | None:
    row = (await execute(conn, sql, params)).mappings().first()
    return None if row is None else dict(row)


async def fetch_all(
    conn: Connection, sql: str, params: Params | None = None
) -> list[dict[str, Any]]:
    return [dict(row) for row in (await execute(conn, sql, params)).mappings()]
