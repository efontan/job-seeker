from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from job_seeker.api.dependencies import Db
from job_seeker.sources import queries

router = APIRouter(prefix="/api/sources")


class SourceUpdate(BaseModel):
    enabled: bool


@router.get("")
async def list_sources(db: Db) -> list[dict[str, Any]]:
    async with db.begin() as conn:
        return await queries.read_sources(conn)


@router.patch("/{source_id}")
async def update_source(source_id: int, body: SourceUpdate, db: Db) -> dict[str, Any]:
    async with db.begin() as conn:
        await queries.set_enabled(conn, source_id, body.enabled)
        updated = await queries.read_sources(conn, source_id)
    if not updated:
        raise HTTPException(404, "Source not found")
    return updated[0]
