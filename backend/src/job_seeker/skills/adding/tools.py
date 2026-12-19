import re
from collections.abc import Sequence
from typing import Any, Literal

from pydantic import HttpUrl, ValidationError

from job_seeker.agent.interface import AgentError
from job_seeker.manual_jobs import UnreadableJob, add_manual_job
from job_seeker.skills.context import SkillContext, Tools

MAX_URL_CHARS = 2000


def tools(context: SkillContext) -> Tools:
    async def add_job(
        url: str | None = None,
        description_in: Literal["latest_message", "previous_message"] | None = None,
    ) -> dict[str, Any]:
        """Add a Job to the app, or find it if it is already known.

        Args:
            url: The Job's page, exactly as the owner wrote it.
            description_in: Which of the owner's messages has the description, if they pasted it.
        """
        messages = context.owner_messages
        # Other text could ask for it to be opened, with what the Agent knows as part of it.
        if url is not None:
            if not _wrote(messages, url):
                return {"error": "Only a URL that the owner wrote, copied exactly, can be opened."}
            url = url if "://" in url else f"https://{url}"
        if url is not None and not _is_usable(url):
            return {"error": "This is not the URL of a web page."}
        text = None
        if description_in is not None:
            back = 1 if description_in == "latest_message" else 2
            if len(messages) < back:
                return {"error": "There is no previous message."}
            text = messages[-back]
        try:
            job_id, created = await add_manual_job(
                context.db,
                context.agent,
                context.pages,
                context.publisher,
                url=url,
                text=text,
                now=context.now,
            )
        except (UnreadableJob, AgentError) as exc:
            return {"error": str(exc)}
        return {"job_id": job_id, "already_known": not created}

    return [add_job]


def _wrote(messages: Sequence[str], url: str) -> bool:
    """Whether the owner wrote `url`, maybe without its https://, as people do."""
    if "://" in url and any(url in message for message in messages):
        return True
    # From its start: the end of a host name is the name of another host.
    bare = re.compile(r"(?<![\w.:/@-])" + re.escape(url.removeprefix("https://")))
    return any(bare.search(message) for message in messages)


def _is_usable(url: str) -> bool:
    try:
        HttpUrl(url)
    except ValidationError:
        return False
    return len(url) <= MAX_URL_CHARS
