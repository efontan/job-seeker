"""The Telegram Channel: the owner talks to the Agent in the Ask topic."""

import asyncio
import contextlib
import logging
import re
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from contextlib import asynccontextmanager
from html import escape
from typing import Any

from pydantic import BaseModel, Field, ValidationError

from job_seeker.agent.interface import AnswerFinished
from job_seeker.config import TelegramConfig
from job_seeker.conversations import Channel, Conversations, failure_message
from job_seeker.db import make_storable
from job_seeker.telegram import TelegramClient, TelegramRejected, TelegramUnavailable

logger = logging.getLogger(__name__)

NEW_CONVERSATION = re.compile(r"/new(@\w+)?")
# Telegram takes 4096, but counts most emoji as two.
MAX_MESSAGE_CHARS = 3800
# Telegram's apps split a long text, at a space if there is one, so each part but the last is
# nearly as long as a message can be.
SPLIT_CHARS = 3500
NEXT_PART_SECONDS = 2
TYPING_SECONDS = 4
ATTEMPTS = 5
RETRY_SECONDS = 5


class _Id(BaseModel):
    id: int


class _Message(BaseModel):
    sender: _Id = Field(alias="from")
    chat: _Id
    message_thread_id: int
    text: str = Field(min_length=1)


class AskTopic:
    """Questions wait in memory for their turn: one that a restart loses, the owner sees
    unanswered and can ask again."""

    def __init__(
        self,
        telegram: TelegramClient,
        config: TelegramConfig,
        conversations: Conversations,
        pause: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._telegram = telegram
        self._config = config
        self._conversations = conversations
        self._pause = pause
        self._texts: asyncio.Queue[str] = asyncio.Queue()

    @property
    def waiting(self) -> bool:
        return not self._texts.empty()

    async def receive(self, content: Any) -> None:
        """Take a message if it is the owner's, in the Ask topic. `content` is Telegram's."""
        try:
            message = _Message.model_validate(content)
        except ValidationError:
            return
        config = self._config
        place = (message.chat.id, message.message_thread_id)
        if place != (config.chat_id, config.ask_topic_id):
            return
        if message.sender.id != config.owner_id:
            logger.warning("ignored a message from someone else")
            return
        self._texts.put_nowait(make_storable(message.text))

    async def answer(self) -> None:
        """Answer questions, one at a time, until cancelled."""
        while True:
            try:
                await self.answer_next()
            except (TelegramUnavailable, TelegramRejected) as exc:
                logger.warning("an answer could not be sent: %s", exc)
            except Exception:
                logger.exception("a question could not be answered")

    async def answer_next(self) -> None:
        question = await self._next_question()
        if NEW_CONVERSATION.fullmatch(question.strip()):
            await self._conversations.start_new(Channel.TELEGRAM)
            await self._send("This is a new conversation.")
            return
        answer = ""
        async with self._typing():
            try:
                async for event in self._conversations.ask(Channel.TELEGRAM, question):
                    if isinstance(event, AnswerFinished):
                        answer = event.answer
            except Exception as exc:
                answer = f"⚠️ {failure_message(exc)}"
        for part in _parts(answer):
            await self._send(part)

    async def _next_question(self) -> str:
        parts = [await self._texts.get()]
        while len(parts[-1]) >= SPLIT_CHARS:
            try:
                parts.append(await asyncio.wait_for(self._texts.get(), NEXT_PART_SECONDS))
            except TimeoutError:
                break
        return "\n".join(parts)

    @asynccontextmanager
    async def _typing(self) -> AsyncIterator[None]:
        async def keep_typing() -> None:
            while True:
                with contextlib.suppress(TelegramUnavailable, TelegramRejected):
                    await self._telegram.show_typing(
                        self._config.chat_id, self._config.ask_topic_id
                    )
                await asyncio.sleep(TYPING_SECONDS)

        task = asyncio.create_task(keep_typing())
        try:
            yield
        finally:
            task.cancel()

    async def _send(self, text: str) -> None:
        """Send `text`, which can take a few attempts. It may arrive twice, but not go missing."""
        html = _html(text)
        for attempt in range(1, ATTEMPTS + 1):
            try:
                await self._telegram.send_message(
                    self._config.chat_id, self._config.ask_topic_id, html
                )
                return
            except TelegramRejected:
                if html == escape(text):
                    raise
                html = escape(text)
            except TelegramUnavailable as exc:
                if attempt == ATTEMPTS:
                    raise
                await self._pause(max(RETRY_SECONDS * attempt, exc.retry_after))


def _parts(text: str) -> Iterator[str]:
    """`text` cut where lines end, to fit in messages."""
    part = ""
    for line in text.strip().split("\n"):
        while len(line) > MAX_MESSAGE_CHARS:
            if part:
                yield part
                part = ""
            yield line[:MAX_MESSAGE_CHARS]
            line = line[MAX_MESSAGE_CHARS:]
        if part and len(part) + 1 + len(line) > MAX_MESSAGE_CHARS:
            yield part
            part = line
        else:
            part = f"{part}\n{line}" if part else line
    if part.strip():
        yield part


def _html(text: str) -> str:
    """Telegram's HTML for the little Markdown the Agent is told to use."""
    html = re.sub(r"\[([^\]\n]+)\]\((https?://[^\s)]+)\)", r'<a href="\2">\1</a>', escape(text))
    return re.sub(r"\*\*([^*\n]+)\*\*", r"<b>\1</b>", html)
