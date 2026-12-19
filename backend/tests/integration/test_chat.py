"""The dashboard chat, from the WebSocket to the database."""

import asyncio
import json
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from pydantic_ai.exceptions import ModelHTTPError
from websockets.asyncio.client import ClientConnection, connect
from websockets.exceptions import InvalidStatus

from job_seeker.agent.openrouter_agent import OpenRouterAgent
from job_seeker.api.app import create_app
from job_seeker.config import Settings
from job_seeker.spending import SpendLedger
from tests.integration.chat_helpers import ScriptedModel, free, listening

pytestmark = pytest.mark.integration

ART = ZoneInfo("America/Argentina/Buenos_Aires")


class Chat:
    def __init__(self, socket: ClientConnection) -> None:
        self._socket = socket

    async def read(self) -> dict[str, Any]:
        return json.loads(await asyncio.wait_for(self._socket.recv(), 10))

    async def send(self, **message: Any) -> None:
        await self.send_raw(json.dumps(message))

    async def send_raw(self, message: str) -> None:
        await self._socket.send(message)

    async def ask(self, text: str, **more: Any) -> list[dict[str, Any]]:
        """Everything sent back, up to the answer or the error."""
        await self.send(type="ask", text=text, **more)
        received = [await self.read()]
        while received[-1]["type"] not in ("answer", "error"):
            received.append(await self.read())
        return received


def turn(question: str, answer: str, *, failed: bool = False, profile: Any = None) -> dict:
    return {"question": question, "answer": answer, "failed": failed, "profile": profile}


type Connect = Callable[..., Any]


@pytest.fixture
def model() -> ScriptedModel:
    return ScriptedModel()


@pytest.fixture
async def host(db, database_url, model) -> AsyncIterator[str]:
    settings = Settings(database_url=database_url, frontend_dist=Path("/nonexistent"))
    agent = OpenRouterAgent(db, SpendLedger(db, ART), model.build, free)
    async with listening(create_app(settings, agent)) as host:
        yield host


@pytest.fixture
def open_chat(host) -> Connect:
    @asynccontextmanager
    async def open_chat(channel: str = "dashboard", **options: Any) -> AsyncIterator[Chat]:
        async with connect(f"ws://{host}/api/chat/{channel}", **options) as socket:
            yield Chat(socket)

    return open_chat


async def test_a_reply_is_streamed_as_it_is_written_and_kept(open_chat, model) -> None:
    model.steps = [["Hola, ", "¿qué buscás?"]]
    model.hold = asyncio.Event()
    async with open_chat() as chat:
        assert await chat.read() == {"type": "conversation", "turns": []}
        await chat.send(type="ask", text="Hola")
        # The rest is not written yet.
        assert await chat.read() == {"type": "text", "text": "Hola, "}
        model.hold.set()
        assert await chat.read() == {"type": "text", "text": "¿qué buscás?"}
        assert await chat.read() == {"type": "answer", "answer": "Hola, ¿qué buscás?"}

    async with open_chat() as chat:
        turns = [turn("Hola", "Hola, ¿qué buscás?")]
        assert await chat.read() == {"type": "conversation", "turns": turns}
        model.steps = [["Sí"]]
        await chat.ask("¿Te acordás?")
    assert "qué buscás" in model.seen()


async def test_an_answer_is_completed_when_the_owner_leaves(open_chat, model) -> None:
    model.steps = [["One, ", "two"]]
    model.hold = asyncio.Event()
    async with open_chat() as chat:
        await chat.read()
        await chat.send(type="ask", text="Count")
        await chat.read()
    async with open_chat() as chat:  # it waits for the answer
        model.hold.set()
        turns = [turn("Count", "One, two")]
        assert await chat.read() == {"type": "conversation", "turns": turns}


async def test_a_new_conversation_forgets_the_one_before(open_chat, model) -> None:
    model.steps = [["Noted"], ["Who?"]]
    async with open_chat() as chat:
        await chat.read()
        await chat.ask("My name is Ana")
        await chat.send(type="new")
        assert await chat.read() == {"type": "conversation", "turns": []}
        await chat.ask("What is my name?")
    assert "Ana" not in model.seen()


async def test_each_channel_has_its_own_conversation(open_chat, model) -> None:
    model.steps = [["Noted"]]
    async with open_chat() as chat:
        await chat.read()
        await chat.ask("My name is Ana")
    async with open_chat("profile") as chat:
        assert await chat.read() == {"type": "conversation", "turns": []}


async def test_a_failed_answer_is_kept_and_the_agent_knows_of_it(open_chat, model) -> None:
    """What its tools did before it failed stays done."""
    model.steps = [("start_collection_run", {}), RuntimeError("boom"), ["Checking"]]
    async with open_chat() as chat:
        await chat.read()
        await chat.ask("Look for new Jobs")
    async with open_chat() as chat:
        failed = turn("Look for new Jobs", "Something went wrong. Try again.", failed=True)
        assert await chat.read() == {"type": "conversation", "turns": [failed]}
        await chat.ask("Well?")
    assert "Look for new Jobs" in model.seen()


async def test_a_profile_proposed_while_away_can_still_be_used(open_chat, model) -> None:
    model.steps = [("change_profile", {"summary": "Platform engineer"}), ["Filled ", "in"]]
    model.hold = asyncio.Event()
    async with open_chat("profile") as chat:
        await chat.read()
        await chat.send(type="ask", text="I do platform", profile={})
        while (await chat.read())["type"] != "text":
            pass
    async with open_chat("profile") as chat:
        model.hold.set()
        [kept] = (await chat.read())["turns"]
    assert kept["profile"]["summary"] == "Platform engineer"


async def test_an_unusable_profile_form_is_explained(open_chat, model) -> None:
    async with open_chat("profile") as chat:
        await chat.read()
        profile = {"technologies": [{"name": ""}]}
        [error] = await chat.ask("Hello", profile=profile)
    assert "Profile form" in error["detail"]


async def test_a_failed_answer_is_explained_and_the_chat_goes_on(open_chat, model) -> None:
    model.steps = [ModelHTTPError(503, "some/model"), RuntimeError("secret detail"), ["Better"]]
    async with open_chat() as chat:
        await chat.read()
        [error] = await chat.ask("Hello")
        assert error["type"] == "error" and "503" in error["detail"]
        assert (await chat.ask("Hello"))[-1]["detail"] == "Something went wrong. Try again."
        assert (await chat.ask("Hello"))[-1] == {"type": "answer", "answer": "Better"}


@pytest.mark.parametrize(
    "message",
    [
        "not json",
        '{"type": "other"}',
        '{"type": "ask", "text": ""}',
        '{"type": "ask", "text": "NUL \\u0000"}',
        '{"type": "ask", "text": "x", "profile": {"years_of_experience": -1}}',
    ],
)
async def test_unusable_messages_are_refused(open_chat, model, message) -> None:
    async with open_chat() as chat:
        await chat.read()
        await chat.send_raw(message)
        assert (await chat.read())["type"] == "error"
    assert model.requests == []


async def test_what_the_model_writes_can_always_be_kept(open_chat, model) -> None:
    model.steps = [["a\0b"]]
    async with open_chat() as chat:
        await chat.read()
        await chat.ask("Hello")
    async with open_chat() as chat:
        assert (await chat.read())["turns"] == [turn("Hello", "ab")]


async def test_other_sites_cannot_open_the_chat(open_chat, host) -> None:
    for headers in ({"Origin": "https://evil.example"}, {"Origin": "null"}):
        with pytest.raises(InvalidStatus) as refused:
            async with open_chat(additional_headers=headers):
                pass
        assert refused.value.response.status_code == 403
    async with open_chat(additional_headers={"Origin": f"http://{host}"}) as chat:
        assert (await chat.read())["type"] == "conversation"


async def test_the_chat_only_answers_to_known_host_names(host) -> None:
    address, port = host.split(":")
    with pytest.raises(InvalidStatus) as refused:
        async with connect(f"ws://evil.example:{port}/api/chat/dashboard", host=address):
            pass
    assert refused.value.response.status_code == 403
