"""Postgres access: a psycopg connection pool and plain SQL (ADR 0006).

`async with db.connection() as conn:` is one transaction: it commits on success and rolls
back on an exception. Rows come back as dicts.
"""

from typing import Any

from psycopg import AsyncConnection
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

type Connection = AsyncConnection[dict[str, Any]]
type Database = AsyncConnectionPool[Connection]


def create_database(database_url: str) -> Database:
    """A pool that is still closed: open it with `async with`."""
    return AsyncConnectionPool(
        database_url,
        min_size=1,
        max_size=10,
        timeout=10,
        kwargs={"row_factory": dict_row},
        # Replace connections broken by a database restart before handing them out.
        check=AsyncConnectionPool.check_connection,
        open=False,
    )


async def fetch_one(conn: Connection, sql: str, params: Any = None) -> dict[str, Any] | None:
    return await (await conn.execute(sql, params)).fetchone()


async def fetch_all(conn: Connection, sql: str, params: Any = None) -> list[dict[str, Any]]:
    return await (await conn.execute(sql, params)).fetchall()
