from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter
from sqlalchemy import select

from job_seeker.api.dependencies import Session
from job_seeker.collection.runs import request_run
from job_seeker.models import CollectionRun

router = APIRouter(prefix="/api/collection-runs")


def _run_json(run: CollectionRun) -> dict[str, Any]:
    return {
        "id": run.id,
        "trigger": run.trigger,
        "status": run.status,
        "requested_at": run.requested_at,
        "started_at": run.started_at,
        "finished_at": run.finished_at,
        "stats": run.stats,
    }


@router.post("", status_code=202)
async def trigger_collection_run(session: Session) -> dict[str, Any]:
    """Request a manual run; the worker picks it up. Coalesces with an active run."""
    async with session.begin():
        run = await request_run(session, "manual", datetime.now(UTC))
    return _run_json(run)


@router.get("")
async def list_collection_runs(session: Session, limit: int = 20) -> list[dict[str, Any]]:
    runs = await session.scalars(
        select(CollectionRun).order_by(CollectionRun.id.desc()).limit(min(limit, 100))
    )
    return [_run_json(run) for run in runs]
