"""Queries over Sources."""

from typing import Any

from job_seeker.db import Connection, execute, fetch_all, fetch_one

# Kind of the Source that holds the Listings of Jobs the owner adds by hand. It is never
# fetched, so its Listings say nothing about whether a Job is still open.
MANUAL_SOURCE_KIND = "manual"


async def read_sources(conn: Connection, source_id: int | None = None) -> list[dict[str, Any]]:
    """Every Source, or just one, with its open Jobs and what the latest finished
    Collection Run that fetched it reported for it."""
    rows = await fetch_all(
        conn,
        """
        SELECT s.id, s.kind, s.name, s.enabled,
               (SELECT count(DISTINCT j.id)
                FROM listings l JOIN jobs j ON j.id = l.job_id
                WHERE l.source_id = s.id AND l.gone_at IS NULL AND j.closed_at IS NULL
               ) AS open_jobs,
               run.id AS run_id, run.finished_at, run.stats
        FROM sources s
        LEFT JOIN LATERAL (
            SELECT r.id, r.finished_at, r.stats -> s.name AS stats
            FROM collection_runs r
            WHERE r.finished_at IS NOT NULL AND r.stats ? s.name
            ORDER BY r.id DESC LIMIT 1
        ) run ON true
        WHERE CAST(:source_id AS int) IS NULL OR s.id = :source_id
        ORDER BY s.name
        """,
        {"source_id": source_id},
    )
    for row in rows:
        run = {"run_id": row.pop("run_id"), "finished_at": row.pop("finished_at")}
        stats = row.pop("stats")
        row["last_run"] = None if run["run_id"] is None else {**run, **stats}
    return rows


async def set_enabled(conn: Connection, source_id: int, enabled: bool) -> None:
    await execute(
        conn,
        "UPDATE sources SET enabled = :enabled WHERE id = :source_id",
        {"enabled": enabled, "source_id": source_id},
    )


async def sources_to_fetch(conn: Connection) -> list[dict[str, Any]]:
    return await fetch_all(
        conn,
        """
        SELECT id, kind, name, config FROM sources
        WHERE enabled AND kind <> :manual ORDER BY id
        """,
        {"manual": MANUAL_SOURCE_KIND},
    )


async def manual_source_id(conn: Connection) -> int:
    """The Source of Jobs added by hand, created the first time it is needed."""
    source = await fetch_one(
        conn,
        """
        INSERT INTO sources (kind, name, enabled) VALUES (:kind, 'Added by hand', false)
        ON CONFLICT (name) DO UPDATE SET kind = excluded.kind
        RETURNING id
        """,
        {"kind": MANUAL_SOURCE_KIND},
    )
    return source["id"]
