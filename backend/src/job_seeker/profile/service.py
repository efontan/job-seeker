"""Saving the Profile."""

from typing import Any

from job_seeker.db import Connection
from job_seeker.profile import queries
from job_seeker.profile.models import Profile


async def save_profile(conn: Connection, profile: Profile) -> dict[str, Any]:
    """Save `profile` as a new Profile Version. Saving it unchanged keeps the current one,
    so Evaluations do not become outdated for nothing."""
    current = await queries.current_version(conn)
    if current is not None and Profile.model_validate(current["data"]) == profile:
        return current
    return await queries.add_version(conn, profile)
