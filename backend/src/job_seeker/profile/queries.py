"""Queries over Profile Versions."""

from typing import Any

from psycopg.types.json import Jsonb

from job_seeker.db import Connection, fetch_all, fetch_one
from job_seeker.profile.models import Profile


async def current_version(conn: Connection) -> dict[str, Any] | None:
    return await fetch_one(
        conn, "SELECT id, data, created_at FROM profile_versions ORDER BY id DESC LIMIT 1"
    )


async def latest_versions(conn: Connection) -> list[dict[str, Any]]:
    return await fetch_all(
        conn, "SELECT id, data, created_at FROM profile_versions ORDER BY id DESC LIMIT 50"
    )


async def add_version(conn: Connection, profile: Profile) -> dict[str, Any]:
    return await fetch_one(
        conn,
        "INSERT INTO profile_versions (data) VALUES (:data) RETURNING id, data, created_at",
        {"data": Jsonb(profile.model_dump(mode="json"))},
    )
