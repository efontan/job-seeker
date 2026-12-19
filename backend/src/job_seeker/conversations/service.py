"""Conversations with the Agent, which every Channel goes through (ADR 0002)."""

import asyncio
import logging
from collections import defaultdict
from collections.abc import AsyncIterator, Callable
from contextlib import aclosing
from dataclasses import dataclass
from datetime import UTC, datetime, tzinfo
from enum import StrEnum
from typing import Any

from job_seeker.agent.interface import Agent, AgentError, AnswerFinished, ChatEvent
from job_seeker.conversations import queries
from job_seeker.db import Database, make_storable
from job_seeker.events import EventPublisher
from job_seeker.manual_jobs import PageReader
from job_seeker.profile import Profile
from job_seeker.skills import ProfileDraft, SkillContext, load_skills
from job_seeker.spending import SpendCapReached

logger = logging.getLogger(__name__)

MAX_SHOWN_TURNS = 100
# What the Agent remembers of a conversation, so a long one does not cost more and more.
MAX_REMEMBERED_TURNS = 20
MAX_REMEMBERED_CHARS = 300_000


class Channel(StrEnum):
    """Where the owner talks to the Agent. The conversations table constrains the same values."""

    DASHBOARD = "dashboard"
    PROFILE = "profile"  # the dashboard chat next to the Profile form
    TELEGRAM = "telegram"


DASHBOARD_STYLE = (
    "The answer is shown in the app's dashboard, as Markdown. Link each Job you name to its page: "
    "[Backend Engineer](/jobs/12)."
)
STYLES = {
    Channel.DASHBOARD: f"{DASHBOARD_STYLE} To change the Profile, the owner goes to the "
    "[Profile page](/profile), which has a chat for it.",
    Channel.PROFILE: f"{DASHBOARD_STYLE} The chat is next to the form with the Profile.",
    Channel.TELEGRAM: "The answer is a Telegram message, read on a phone: a few short lines. Use "
    "no Markdown but **bold** and [links](https://...): no tables or headings. Link each Job you "
    "name to its url. The Profile can only be changed on the dashboard's Profile page.",
}


@dataclass(frozen=True)
class ProfileProposed:
    """The Profile as the Agent suggests it. The owner reviews and saves it."""

    profile: Profile


class Conversations:
    def __init__(
        self,
        db: Database,
        agent: Agent,
        pages: PageReader,
        publisher: EventPublisher,
        tz: tzinfo,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._db = db
        self._agent = agent
        self._pages = pages
        self._publisher = publisher
        self._tz = tz
        self._clock = clock
        # One turn at a time in each Channel, so every turn knows the one before.
        self._turns: defaultdict[Channel, asyncio.Lock] = defaultdict(asyncio.Lock)

    async def history(self, channel: Channel) -> list[dict[str, Any]]:
        """The turns of the current conversation, waiting for the one being answered."""
        async with self._turns[channel], self._db.begin() as conn:
            conversation_id = await queries.latest_conversation(conn, channel)
            if conversation_id is None:
                return []
            return await queries.read_turns(conn, conversation_id, MAX_SHOWN_TURNS)

    async def start_new(self, channel: Channel) -> None:
        async with self._turns[channel], self._db.begin() as conn:
            await queries.add_conversation(conn, channel)

    async def ask(
        self, channel: Channel, text: str, profile: Profile | None = None
    ) -> AsyncIterator[ChatEvent | ProfileProposed]:
        """What the Agent answers to `text`. The turn is kept once it is complete. `profile` is
        the one in the form, unsaved edits included, when there is a form to fill in."""
        async with self._turns[channel]:
            async with self._db.begin() as conn:
                conversation_id = await queries.latest_conversation(conn, channel)
                if conversation_id is None:
                    conversation_id = await queries.add_conversation(conn, channel)
                turns = await queries.recent_memory(
                    conn,
                    conversation_id,
                    max_turns=MAX_REMEMBERED_TURNS,
                    max_chars=MAX_REMEMBERED_CHARS,
                )
            draft = None if profile is None else ProfileDraft(profile)
            now = self._clock()
            local_time = f"{now.astimezone(self._tz):%A %Y-%m-%d %H:%M}"
            context = SkillContext(
                db=self._db,
                agent=self._agent,
                pages=self._pages,
                publisher=self._publisher,
                now=now,
                owner_messages=[*(turn["question"] for turn in turns), text],
                draft=draft,
            )
            answering = self._agent.chat(
                text,
                instructions=f"{STYLES[channel]}\nIt is {local_time}.",
                skills=load_skills(context),
                memory=[message for turn in turns for message in turn["memory"]],
            )
            async with aclosing(answering) as events:
                async for event in events:
                    if isinstance(event, AnswerFinished):
                        async with self._db.begin() as conn:
                            await queries.add_turn(
                                conn,
                                conversation_id,
                                question=text,
                                answer=make_storable(event.answer),
                                memory=make_storable(event.memory),
                            )
                        if draft is not None and draft.changed:
                            yield ProfileProposed(draft.profile)
                    yield event


def failure_message(exc: Exception) -> str:
    """What to tell the owner when an answer fails."""
    if isinstance(exc, AgentError | SpendCapReached):
        return str(exc)
    logger.error("a conversation failed", exc_info=exc)
    return "Something went wrong. Try again."
