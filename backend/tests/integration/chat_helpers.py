"""What the tests of the Channels share: a scripted model and a server to connect to."""

import asyncio
import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from copy import deepcopy
from decimal import Decimal
from typing import Any

import uvicorn
from fastapi import FastAPI
from pydantic_ai.messages import ModelMessage, ModelMessagesTypeAdapter
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, FunctionModel

from job_seeker.agent.prices import PriceLimit


async def free(_: str) -> PriceLimit:
    return PriceLimit(prompt=Decimal(0), completion=Decimal(0))


class ScriptedModel:
    """Streams `steps` in order: the chunks of a text, or a tool to call with its arguments,
    and maybe a remark before."""

    def __init__(self, *steps: list[str] | tuple[Any, ...] | Exception) -> None:
        self.steps = list(steps)
        self.requests: list[list[ModelMessage]] = []
        self.infos: list[AgentInfo] = []
        self.hold: asyncio.Event | None = None

    async def _stream(self, messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[Any]:
        self.requests.append(deepcopy(messages))  # they change once the answer is complete
        self.infos.append(info)
        step = self.steps.pop(0)
        if isinstance(step, Exception):
            raise step
        if isinstance(step, tuple):
            name, arguments, *remark = step
            for text in remark:
                yield text
            call_id = f"call_{len(self.requests)}"
            yield {0: DeltaToolCall(name, json.dumps(arguments), tool_call_id=call_id)}
            return
        for n, chunk in enumerate(step):
            if n and self.hold:
                await self.hold.wait()
            yield chunk

    def build(self, model_id: str, *, decision: bool = False) -> FunctionModel:
        return FunctionModel(stream_function=self._stream, model_name=model_id)

    def seen(self, request: int = -1) -> str:
        """Everything a request told the model, as JSON."""
        return ModelMessagesTypeAdapter.dump_json(self.requests[request]).decode()

    def results(self) -> list[Any]:
        """What the tools answered, in order, as of the last request."""
        return [
            part.content
            for message in self.requests[-1]
            for part in message.parts
            if part.part_kind in ("tool-return", "retry-prompt")
        ]


@asynccontextmanager
async def listening(app: FastAPI) -> AsyncIterator[str]:
    """Serves `app` for real, since WebSockets need a connection. Gives its host and port."""
    server = uvicorn.Server(uvicorn.Config(app, port=0, log_level="warning"))
    task = asyncio.create_task(server.serve())
    while not server.started:
        if task.done():
            task.result()
        await asyncio.sleep(0.01)
    yield f"127.0.0.1:{server.servers[0].sockets[0].getsockname()[1]}"
    server.should_exit = True
    await task
