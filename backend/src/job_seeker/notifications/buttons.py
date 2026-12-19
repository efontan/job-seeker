"""The Save and Dismiss buttons of Match Notifications.

Presses are asked for (long polling), since Telegram cannot reach the app to deliver them.
"""

import asyncio
import contextlib
import logging
from typing import Annotated, Any

from pydantic import BaseModel, Field, StringConstraints, ValidationError

from job_seeker.config import TelegramConfig
from job_seeker.db import Database
from job_seeker.notifications import queries
from job_seeker.notifications.messages import BUTTONS, match_buttons
from job_seeker.telegram import TelegramClient, TelegramRejected, TelegramUnavailable

logger = logging.getLogger(__name__)

WAIT_SECONDS = 50
RETRY_SECONDS = 10


class _Id(BaseModel):
    id: int


class _Message(BaseModel):
    message_id: int
    chat: _Id


class _Press(BaseModel):
    id: str
    sender: _Id = Field(alias="from")
    message: _Message
    data: Annotated[str, StringConstraints(pattern=rf"^({'|'.join(BUTTONS)}):[0-9]{{1,18}}$")]


class ButtonListener:
    def __init__(self, db: Database, telegram: TelegramClient, config: TelegramConfig) -> None:
        self._db = db
        self._telegram = telegram
        self._config = config
        self._offset = 0

    async def listen(self) -> None:
        """Handle presses until cancelled."""
        while True:
            try:
                await self.poll()
            except Exception as exc:
                logger.warning("button presses wait: %s: %s", type(exc).__name__, exc)
                await asyncio.sleep(max(RETRY_SECONDS, getattr(exc, "retry_after", 0)))

    async def poll(self) -> None:
        """Wait for presses and handle them. One that fails is given again by the next call."""
        updates = await self._telegram.get_updates(self._offset, ["callback_query"], WAIT_SECONDS)
        for update in updates:
            await self._handle(update)
            self._offset = update["update_id"] + 1

    async def _handle(self, update: dict[str, Any]) -> None:
        try:
            press = _Press.model_validate(update.get("callback_query"))
        except ValidationError:
            return
        message = press.message
        if press.sender.id != self._config.owner_id or message.chat.id != self._config.chat_id:
            logger.warning("ignored a button pressed by someone else")
            return

        name, _, job = press.data.partition(":")
        wanted, _ = BUTTONS[name]
        async with self._db.begin() as conn:
            status = await queries.save_or_dismiss(conn, int(job), wanted)
        if status is None:
            answer = "This Job no longer exists"
        else:
            answer = status.capitalize() if status == wanted else f"Already {status.capitalize()}"
        # The status is saved, so the press must not be handled again: the owner may have chosen
        # something else since. Showing it fails when the press is too old to answer, the buttons
        # already look like that, or Telegram is unavailable.
        with contextlib.suppress(TelegramRejected, TelegramUnavailable):
            await self._telegram.answer_button(press.id, answer)
        if status is not None:
            with contextlib.suppress(TelegramRejected, TelegramUnavailable):
                await self._telegram.edit_buttons(
                    message.chat.id, message.message_id, match_buttons(int(job), status)
                )
