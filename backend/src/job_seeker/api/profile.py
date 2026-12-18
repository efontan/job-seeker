from typing import Any

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field

from job_seeker.agent import Agent
from job_seeker.api.dependencies import Db
from job_seeker.db import fetch_all
from job_seeker.profile import Profile, current_version, save_profile

router = APIRouter(prefix="/api/profile")


class DraftRequest(BaseModel):
    text: str = Field(min_length=1, max_length=100_000)
    # The Profile as it is in the form, unsaved edits included.
    current: Profile


def _version_json(version: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": version["id"],
        "created_at": version["created_at"],
        # Through the schema, so versions saved before a field existed get its default.
        "profile": Profile.model_validate(version["data"]),
    }


@router.get("")
async def read_profile(db: Db) -> dict[str, Any]:
    """The current Profile Version; id is null until a Profile is saved."""
    async with db.connection() as conn:
        version = await current_version(conn)
    if version is None:
        return {"id": None, "created_at": None, "profile": Profile()}
    return _version_json(version)


@router.put("")
async def write_profile(profile: Profile, db: Db) -> dict[str, Any]:
    async with db.connection() as conn:
        version = await save_profile(conn, profile)
    return _version_json(version)


@router.get("/versions")
async def list_profile_versions(db: Db) -> list[dict[str, Any]]:
    async with db.connection() as conn:
        versions = await fetch_all(
            conn, "SELECT id, data, created_at FROM profile_versions ORDER BY id DESC LIMIT 50"
        )
    return [_version_json(version) for version in versions]


@router.post("/draft")
async def draft_profile(body: DraftRequest, request: Request) -> Profile:
    """Have the Agent propose a Profile from free text. Nothing is saved."""
    agent: Agent = request.app.state.agent
    return await agent.draft_profile(body.text, body.current)
