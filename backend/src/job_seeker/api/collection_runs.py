from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Query

from job_seeker.api.dependencies import Db
from job_seeker.collection.runs import RUN_COLUMNS, request_run
from job_seeker.db import fetch_all

router = APIRouter(prefix="/api/collection-runs")


@router.post("", status_code=202)
async def trigger_collection_run(db: Db) -> dict[str, Any]:
    """Request a manual run; the worker picks it up. Coalesces with an active run."""
    async with db.begin() as conn:
        return await request_run(conn, "manual", datetime.now(UTC))


@router.get("")
async def list_collection_runs(
    db: Db, limit: Annotated[int, Query(ge=1, le=100)] = 20
) -> list[dict[str, Any]]:
    async with db.begin() as conn:
        return await fetch_all(
            conn,
            f"SELECT {RUN_COLUMNS} FROM collection_runs ORDER BY id DESC LIMIT :limit",
            {"limit": limit},
        )
