from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from job_seeker.api.dependencies import Db
from job_seeker.db import Connection, execute, fetch_all

router = APIRouter(prefix="/api/sources")


class SourceUpdate(BaseModel):
    enabled: bool


async def _read_sources(conn: Connection, source_id: int | None = None) -> list[dict[str, Any]]:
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


@router.get("")
async def list_sources(db: Db) -> list[dict[str, Any]]:
    async with db.begin() as conn:
        return await _read_sources(conn)


@router.patch("/{source_id}")
async def update_source(source_id: int, body: SourceUpdate, db: Db) -> dict[str, Any]:
    async with db.begin() as conn:
        await execute(
            conn,
            "UPDATE sources SET enabled = :enabled WHERE id = :source_id",
            {"enabled": body.enabled, "source_id": source_id},
        )
        updated = await _read_sources(conn, source_id)
    if not updated:
        raise HTTPException(404, "Source not found")
    return updated[0]
