from datetime import time
from typing import Any

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field

from job_seeker.api.dependencies import Session
from job_seeker.models import AppSettings

router = APIRouter(prefix="/api/settings")


class SettingsUpdate(BaseModel):
    collection_time: str = Field(pattern=r"^([01][0-9]|2[0-3]):[0-5][0-9]$")


def _settings_json(saved: AppSettings, request: Request) -> dict[str, Any]:
    return {
        "collection_time": saved.collection_time.strftime("%H:%M"),
        "collection_timezone": request.app.state.settings.collection_timezone,
    }


@router.get("")
async def read_settings(session: Session, request: Request) -> dict[str, Any]:
    return _settings_json(await session.get_one(AppSettings, 1), request)


@router.put("")
async def save_settings(body: SettingsUpdate, session: Session, request: Request) -> dict[str, Any]:
    """Save the owner's settings; the worker reads them on its next check."""
    async with session.begin():
        saved = await session.get_one(AppSettings, 1)
        saved.collection_time = time.fromisoformat(body.collection_time)
    return _settings_json(saved, request)
