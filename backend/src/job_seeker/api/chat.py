"""The dashboard chat: a Channel over WebSocket."""

import contextlib
from contextlib import aclosing
from typing import Annotated, Any, Literal

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, Field, TypeAdapter

from job_seeker.agent.interface import AnswerFinished, AnswerText, ChatEvent, SkillUsed
from job_seeker.conversations import Channel, Conversations, ProfileProposed, failure_message
from job_seeker.db import is_storable
from job_seeker.profile import Profile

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


@router.websocket("/{channel}")
async def chat(socket: WebSocket, channel: Literal["dashboard", "profile"]) -> None:
    """Sends the conversation so far, and then the answer to each message as it is written."""
    conversations: Conversations = socket.app.state.conversations
    await socket.accept()
    with contextlib.suppress(WebSocketDisconnect):
        await _send_history(socket, conversations, Channel(channel))
        while True:
            try:
                message = MESSAGES.validate_json(await socket.receive_text())
                if isinstance(message, Ask) and not is_storable(message.text):
                    raise ValueError
            except ValueError:
                await socket.send_json({"type": "error", "detail": "This can't be sent."})
                continue
            if isinstance(message, StartNew):
                await conversations.start_new(Channel(channel))
                await _send_history(socket, conversations, Channel(channel))
            else:
                await _answer(socket, conversations, Channel(channel), message)


async def _send_history(socket: WebSocket, conversations: Conversations, channel: Channel) -> None:
    await socket.send_json({"type": "history", "turns": await conversations.history(channel)})


async def _answer(
    socket: WebSocket, conversations: Conversations, channel: Channel, message: Ask
) -> None:
    """The answer is completed even if the owner leaves, so it is there when they return."""
    gone: WebSocketDisconnect | None = None
    try:
        async with aclosing(conversations.ask(channel, message.text, message.profile)) as events:
            async for event in events:
                if gone is None:
                    try:
                        await socket.send_json(_event_json(event))
                    except WebSocketDisconnect as exc:
                        gone = exc
    except Exception as exc:
        detail = failure_message(exc)
        if gone is None:
            await socket.send_json({"type": "error", "detail": detail})
    if gone is not None:
        raise gone


def _event_json(event: ChatEvent | ProfileProposed) -> dict[str, Any]:
    match event:
        case AnswerText(text):
            return {"type": "text", "text": text}
        case SkillUsed(skill):
            return {"type": "skill", "skill": skill}
        case ProfileProposed(profile):
            return {"type": "profile", "profile": profile.model_dump(mode="json")}
        case AnswerFinished(answer):
            return {"type": "answer", "answer": answer}
