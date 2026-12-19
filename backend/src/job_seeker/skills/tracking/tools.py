from typing import Annotated, Literal

from pydantic import Field

from job_seeker.application_status import ApplicationStatus
from job_seeker.jobs.queries import set_application_status
from job_seeker.skills.context import SkillContext, Tools
from job_seeker.skills.types import JobId


def tools(context: SkillContext) -> Tools:
    async def change_application_status(
        job_ids: Annotated[list[JobId], Field(min_length=1, max_length=1000)],
        status: ApplicationStatus | Literal["none"],
    ) -> dict[str, int]:
        """Set the Application Status of Jobs, or clear it with "none". Says how many changed."""
        async with context.db.begin() as conn:
            changed = await set_application_status(
                conn, job_ids, None if status == "none" else status
            )
        return {"changed": changed}

    return [change_application_status]
