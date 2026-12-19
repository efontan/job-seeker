"""Postgres access: SQLAlchemy's engine and connection pool, running plain SQL (ADR 0006).

`async with db.begin() as conn:` takes a connection from the pool for one transaction: it
commits on success and rolls back on an exception. Parameters are named, as in `:job_id`.
Cast them with CAST(:x AS int), since text() misreads `:x::int`.
"""

import math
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
        # Errors are logged and shown; the data that caused them should not be.
        hide_parameters=True,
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


async def read_versions(conn: Connection) -> dict[str, Any]:
    """The schema's migration and the pgvector extension in use."""
    return await fetch_one(
        conn,
        """
        SELECT (SELECT version_num FROM alembic_version) AS schema_version,
               (SELECT extversion FROM pg_extension WHERE extname = 'vector')
                   AS pgvector
        """,
    )


def is_storable(value: Any) -> bool:
    """Whether Postgres can store `value` (JSON-like data) as text or jsonb. It rejects NUL
    characters, broken Unicode and non-finite numbers, all of which JSON can carry."""
    match value:
        case str():
            return _is_clean_text(value)
        case float():
            return math.isfinite(value)
        case Mapping():
            return all(is_storable(key) and is_storable(item) for key, item in value.items())
        case list() | tuple():
            return all(is_storable(item) for item in value)
    return True


def _is_clean_text(text: str) -> bool:
    try:
        text.encode()
    except UnicodeEncodeError:
        return False
    return "\0" not in text


def make_storable(value: Any) -> Any:
    """`value` (JSON-like data) without what `is_storable` finds wrong with it."""
    match value:
        case str() if not _is_clean_text(value):
            return value.encode(errors="replace").decode().replace("\0", "")
        case float() if not math.isfinite(value):
            return None
        case Mapping():
            return {make_storable(key): make_storable(item) for key, item in value.items()}
        case list() | tuple():
            return [make_storable(item) for item in value]
    return value
