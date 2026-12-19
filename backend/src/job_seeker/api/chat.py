"""The dashboard chat: a Channel over WebSocket."""

import asyncio
import contextlib
import logging
from collections.abc import AsyncIterator
from contextlib import aclosing
from typing import Annotated, Any, Literal

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, Field, TypeAdapter, ValidationError

from job_seeker.agent.interface import AnswerText, ChatEvent, SkillUsed
from job_seeker.conversations import AnswerFailed, Channel, Conversations, ProfileProposed
from job_seeker.db import is_storable
from job_seeker.profile import Profile

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/chat")

MAX_TEXT_CHARS = 100_000


class Ask(BaseModel):
    type: Literal["ask"]
    text: str = Field(min_length=1, max_length=MAX_TEXT_CHARS)
    # Next to the Profile form: what is in it, unsaved edits included.
    profile: Profile | None = None


class StartNew(BaseModel):
    type: Literal["new"]


MESSAGES = TypeAdapter(Annotated[Ask | StartNew, Field(discriminator="type")])


type Viewer = asyncio.Queue[dict[str, Any] | None]


class SharedChat:
    """The Conversation of a Channel, the same in every tab that has it open. An answer belongs
    to it and not to the tab that asked, so it goes on when the owner leaves, and can be followed
    from anywhere."""

    def __init__(self, conversations: Conversations, channel: Channel) -> None:
        self._conversations = conversations
        self._channel = channel
        self._viewers: set[Viewer] = set()
        self._answering: dict[str, Any] | None = None  # the question and the answer so far
        self._task: asyncio.Task[None] | None = None
        # Held while the turns change or are read, so no viewer misses a change.
        self._lock = asyncio.Lock()

    @contextlib.asynccontextmanager
    async def join(self) -> AsyncIterator[Viewer]:
        """What to send to a tab: the Conversation, and then whatever happens in it. None means
        that it has to connect again."""
        viewer: Viewer = asyncio.Queue()
        async with self._lock:
            turns = await self._conversations.turns(self._channel)
            viewer.put_nowait(self._shown(turns))
            self._viewers.add(viewer)
        try:
            yield viewer
        finally:
            self._viewers.discard(viewer)

    async def receive(self, viewer: Viewer, message: Ask | StartNew) -> None:
        async with self._lock:
            if self._answering is not None:
                viewer.put_nowait(_refused("The Agent is still answering. Wait for it to finish."))
            elif isinstance(message, StartNew):
                await self._conversations.start_new(self._channel)
                await self._show()
            else:
                self._answering = {"question": message.text, "text": "", "skill": None}
                for each in self._viewers:
                    yours = each is viewer
                    each.put_nowait({"type": "asked", "question": message.text, "yours": yours})
                self._task = asyncio.create_task(self._answer(message))

    async def close(self) -> None:
        if self._task is not None:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)

    async def _answer(self, message: Ask) -> None:
        try:
            events = self._conversations.ask(self._channel, message.text, message.profile)
            async with aclosing(events):
                async for event in events:
                    self._tell(event)
        except Exception:
            logger.exception("a question could not be answered")
        async with self._lock:
            self._answering = None
            try:
                await self._show()
            except Exception:
                logger.exception("the conversation could not be read")
                self._send(None)

    def _tell(self, event: ChatEvent | ProfileProposed | AnswerFailed) -> None:
        match event:
            case AnswerText(text):
                self._answering["text"] += text
                self._answering["skill"] = None
                self._send({"type": "text", "text": text})
            case SkillUsed(skill):
                self._answering |= {"text": "", "skill": skill}
                self._send({"type": "skill", "skill": skill})
            case ProfileProposed(profile, changed):
                self._send(
                    {
                        "type": "profile",
                        "profile": profile.model_dump(mode="json"),
                        "changed": sorted(changed),
                    }
                )
            # How it ended is in the turn, shown next.

    async def _show(self) -> None:
        self._send(self._shown(await self._conversations.turns(self._channel)))

    def _shown(self, turns: list[dict[str, Any]]) -> dict[str, Any]:
        answering = self._answering and dict(self._answering)
        return {"type": "conversation", "turns": turns, "answering": answering}

    def _send(self, message: dict[str, Any] | None) -> None:
        for viewer in self._viewers:
            viewer.put_nowait(message)


@router.websocket("/{channel}")
async def chat(socket: WebSocket, channel: Literal["dashboard", "profile"]) -> None:
    shared: SharedChat = socket.app.state.chats[Channel(channel)]
    await socket.accept()
    async with shared.join() as viewer:
        sending = asyncio.create_task(_send_all(socket, viewer))
        try:
            while True:
                message = _read(await socket.receive_text())
                if isinstance(message, str):
                    viewer.put_nowait(_refused(message))
                else:
                    await shared.receive(viewer, message)
        except WebSocketDisconnect:
            pass
        finally:
            sending.cancel()
            await asyncio.gather(sending, return_exceptions=True)


async def _send_all(socket: WebSocket, viewer: Viewer) -> None:
    while (message := await viewer.get()) is not None:
        await socket.send_json(message)
    await socket.close(1011)


def _refused(detail: str) -> dict[str, Any]:
    """A message that was not taken, unlike a question whose answer failed."""
    return {"type": "refused", "detail": detail}


def _read(sent: str) -> Ask | StartNew | str:
    """The message that the dashboard sent, or what is wrong with it."""
    try:
        message = MESSAGES.validate_json(sent)
    except ValidationError as exc:
        if any("profile" in error["loc"] for error in exc.errors()):
            return "The Profile form has an entry that can't be used. Complete it or remove it."
        return "This can't be sent."
    if isinstance(message, Ask) and not is_storable(message.text):
        return "This can't be sent."
    return message
