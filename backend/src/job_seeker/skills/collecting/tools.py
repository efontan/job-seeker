from typing import Any

from job_seeker.collection.queries import latest_runs
from job_seeker.collection.runs import request_run
from job_seeker.skills.context import SkillContext, Tools


def tools(context: SkillContext) -> Tools:
    async def start_collection_run() -> dict[str, Any]:
        """Start a Collection Run, or find the one already under way."""
        async with context.db.begin() as conn:
            return await request_run(conn, "manual", context.now)

    async def read_collection_runs() -> list[dict[str, Any]]:
        """The latest Collection Runs, newest first, with what each Source gave."""
        async with context.db.begin() as conn:
            return await latest_runs(conn, 5)

    return [start_collection_run, read_collection_runs]
