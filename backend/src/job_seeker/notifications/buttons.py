"""The Save and Dismiss buttons of Match Notifications."""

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


class MatchButtons:
    def __init__(self, db: Database, telegram: TelegramClient, config: TelegramConfig) -> None:
        self._db = db
        self._telegram = telegram
        self._config = config

    async def handle(self, query: Any) -> None:
        """Do what a pressed button says. `query` is Telegram's callback_query."""
        try:
            press = _Press.model_validate(query)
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
