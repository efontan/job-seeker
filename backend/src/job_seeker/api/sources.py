from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from job_seeker.api.dependencies import Session
from job_seeker.models import CollectionRun, Job, Listing, Source

router = APIRouter(prefix="/api/sources")


class SourceUpdate(BaseModel):
    enabled: bool


async def _last_run(session: AsyncSession, source: Source) -> dict[str, Any] | None:
    """What the latest finished Collection Run that fetched this Source reported for it."""
    run = await session.scalar(
        select(CollectionRun)
        .where(CollectionRun.finished_at.is_not(None), CollectionRun.stats.has_key(source.name))
        .order_by(CollectionRun.id.desc())
        .limit(1)
    )
    if run is None:
        return None
    return {"run_id": run.id, "finished_at": run.finished_at, **run.stats[source.name]}


async def _source_json(session: AsyncSession, source: Source) -> dict[str, Any]:
    open_jobs = await session.scalar(
        select(func.count(Job.id.distinct()))
        .join(Listing)
        .where(Listing.source_id == source.id, Listing.gone_at.is_(None), Job.closed_at.is_(None))
    )
    return {
        "id": source.id,
        "kind": source.kind,
        "name": source.name,
        "enabled": source.enabled,
        "open_jobs": open_jobs,
        "last_run": await _last_run(session, source),
    }


@router.get("")
async def list_sources(session: Session) -> list[dict[str, Any]]:
    sources = await session.scalars(select(Source).order_by(Source.name))
    return [await _source_json(session, source) for source in sources]


@router.patch("/{source_id}")
async def update_source(source_id: int, body: SourceUpdate, session: Session) -> dict[str, Any]:
    async with session.begin():
        source = await session.get(Source, source_id)
        if source is None:
            raise HTTPException(404, "Source not found")
        source.enabled = body.enabled
        await session.flush()
        return await _source_json(session, source)
