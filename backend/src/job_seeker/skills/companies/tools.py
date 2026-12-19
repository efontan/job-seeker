from typing import Annotated, Any

from pydantic import Field

from job_seeker.jobs import queries
from job_seeker.jobs.filters import Words
from job_seeker.skills.context import SkillContext, Tools


def tools(context: SkillContext) -> Tools:
    async def read_company(
        name: Annotated[Words, Field(min_length=1)],
    ) -> list[dict[str, Any]]:
        """The Companies whose name contains `name`, the ones with most Jobs first, with how many
        Jobs each has and the latest ones."""
        async with context.db.begin() as conn:
            return await queries.find_companies(conn, name)

    return [read_company]
