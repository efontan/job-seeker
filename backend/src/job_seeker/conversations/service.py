"""Conversations with the Agent, which every Channel goes through (ADR 0002)."""

import asyncio
import logging
from collections import defaultdict
from collections.abc import AsyncIterator, Callable, Sequence
from contextlib import aclosing
from dataclasses import dataclass
from datetime import UTC, datetime, tzinfo
from enum import StrEnum
from typing import Any

from pydantic import ValidationError

from job_seeker.agent.interface import (
    Agent,
    AgentError,
    AnswerFinished,
    ChatEvent,
    PastTurn,
    TurnMemory,
)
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
MAX_QUOTED_CHARS = 500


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


# What the Agent is told of a turn that failed, since its tools may have done something.
FAILED = "Your answer to this failed, maybe after doing part of it. Check before you do it again: "
INTERRUPTED = "The app stopped before this was answered. Part of it may be done."


@dataclass(frozen=True)
class ProfileProposed:
    """The Profile as the Agent suggests it, and the names of the fields it changed. The owner
    reviews and saves it."""

    profile: Profile
    changed: frozenset[str]


@dataclass(frozen=True)
class AnswerFailed:
    """There is no answer. The reason is fit to show the owner."""

    reason: str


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
        self._locks: defaultdict[Channel, asyncio.Lock] = defaultdict(asyncio.Lock)

    async def turns(self, channel: Channel) -> list[dict[str, Any]]:
        """The turns of the current conversation, without the one being answered."""
        async with self._db.begin() as conn:
            conversation_id = await queries.latest_conversation(conn, channel)
            if conversation_id is None:
                return []
            turns = await queries.read_turns(conn, conversation_id, MAX_SHOWN_TURNS)
        if turns and turns[-1]["answer"] is None and self._locks[channel].locked():
            turns.pop()
        return [
            turn if turn["answer"] is not None else {**turn, "answer": INTERRUPTED, "failed": True}
            for turn in turns
        ]

    async def start_new(self, channel: Channel) -> None:
        async with self._locks[channel], self._db.begin() as conn:
            await queries.add_conversation(conn, channel)

    async def ask(
        self, channel: Channel, text: str, profile: Profile | None = None
    ) -> AsyncIterator[ChatEvent | ProfileProposed | AnswerFailed]:
        """What the Agent answers to `text`, ending with AnswerFinished or AnswerFailed. The turn
        is kept from the start, so not even a restart loses it. `profile` is the one in the form,
        unsaved edits included, when there is a form to fill in."""
        async with self._locks[channel]:
            async with self._db.begin() as conn:
                conversation_id = await queries.latest_conversation(conn, channel)
                if conversation_id is None:
                    conversation_id = await queries.add_conversation(conn, channel)
                turns = await queries.recent_turns(
                    conn,
                    conversation_id,
                    max_turns=MAX_REMEMBERED_TURNS,
                    max_chars=MAX_REMEMBERED_CHARS,
                )
                turn_id = await queries.add_turn(
                    conn, conversation_id, text, TurnMemory().model_dump(mode="json")
                )
            draft = None if profile is None else ProfileDraft(profile)
            try:
                async with aclosing(self._answer(channel, text, turns, draft)) as events:
                    async for event in events:
                        if isinstance(event, AnswerFinished):
                            proposed = draft is not None and draft.changed
                            async with self._db.begin() as conn:
                                await queries.finish_turn(
                                    conn,
                                    turn_id,
                                    answer=make_storable(event.answer),
                                    memory=make_storable(event.memory.model_dump(mode="json")),
                                    profile=draft.profile.model_dump(mode="json")
                                    if proposed
                                    else None,
                                )
                            if proposed:
                                yield ProfileProposed(draft.profile, frozenset(draft.changed))
                        yield event
            except Exception as exc:
                reason = _reason(exc)
                async with self._db.begin() as conn:
                    await queries.finish_turn(conn, turn_id, answer=reason, failed=True)
                yield AnswerFailed(reason)

    def _answer(
        self,
        channel: Channel,
        text: str,
        turns: Sequence[dict[str, Any]],
        draft: ProfileDraft | None,
    ) -> AsyncIterator[ChatEvent]:
        now = self._clock()
        context = SkillContext(
            db=self._db,
            agent=self._agent,
            pages=self._pages,
            publisher=self._publisher,
            now=now,
            owner_messages=[*(turn["question"] for turn in turns), text],
            draft=draft,
        )
        notes = [
            STYLES[channel],
            f"It is {now.astimezone(self._tz):%A %Y-%m-%d %H:%M}.",
            *(FAILED + turn["question"][:MAX_QUOTED_CHARS] for turn in turns if turn["failed"]),
        ]
        return self._agent.chat(
            text,
            instructions="\n".join(notes),
            skills=load_skills(context),
            past=[_past(turn) for turn in turns if not turn["failed"]],
        )


def _past(turn: dict[str, Any]) -> PastTurn:
    try:
        memory = TurnMemory.model_validate(turn["memory"])
    except ValidationError:
        # What was said is enough to go on.
        logger.warning("the memory of a turn can't be read")
        memory = TurnMemory()
    return PastTurn(turn["question"], turn["answer"], memory)


def _reason(exc: Exception) -> str:
    if isinstance(exc, AgentError | SpendCapReached):
        return make_storable(str(exc))
    logger.error("a conversation failed", exc_info=exc)
    return "Something went wrong. Try again."
