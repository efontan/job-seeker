from datetime import time
from typing import Any

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field

from job_seeker.api.dependencies import Db
from job_seeker.db import fetch_one

router = APIRouter(prefix="/api/settings")


class SettingsUpdate(BaseModel):
    collection_time: str = Field(pattern=r"^([01][0-9]|2[0-3]):[0-5][0-9]$")


def _settings_json(row: dict[str, Any], request: Request) -> dict[str, Any]:
    return {
        "collection_time": row["collection_time"].strftime("%H:%M"),
        "collection_timezone": request.app.state.settings.collection_timezone,
    }


@router.get("")
async def read_settings(db: Db, request: Request) -> dict[str, Any]:
    async with db.begin() as conn:
        row = await fetch_one(conn, "SELECT collection_time FROM settings")
    return _settings_json(row, request)


@router.put("")
async def save_settings(body: SettingsUpdate, db: Db, request: Request) -> dict[str, Any]:
    """Save the owner's settings; the worker reads them on its next check."""
    async with db.begin() as conn:
        row = await fetch_one(
            conn,
            "UPDATE settings SET collection_time = :collection_time RETURNING collection_time",
            {"collection_time": time.fromisoformat(body.collection_time)},
        )
    return _settings_json(row, request)
