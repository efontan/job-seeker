"""The part of Telegram's Bot API that the app uses."""

import asyncio
import logging
from collections.abc import Awaitable, Callable, Mapping, Sequence
from typing import Any

import httpx
from pydantic import SecretStr

logger = logging.getLogger(__name__)

API = "https://api.telegram.org"
WAIT_SECONDS = 50
RETRY_SECONDS = 10

# Labels with the data that pressing them sends.
type Buttons = Sequence[tuple[str, str]]


class TelegramUnavailable(Exception):
    """Nothing can be sent for now. The request may still have been carried out."""

    def __init__(self, message: str, retry_after: float = 0) -> None:
        super().__init__(message)
        self.retry_after = retry_after


class TelegramRejected(Exception):
    """Telegram refuses this request, though others may work."""


class TelegramClient:
    def __init__(self, client: httpx.AsyncClient, token: SecretStr) -> None:
        self._client = client
        self._token = token

    async def send_message(
        self, chat_id: int, topic_id: int, html: str, buttons: Buttons = ()
    ) -> None:
        message = {
            "chat_id": chat_id,
            "message_thread_id": topic_id,
            "text": html,
            "parse_mode": "HTML",
            "link_preview_options": {"is_disabled": True},
        }
        if buttons:
            message["reply_markup"] = _keyboard(buttons)
        await self._call("sendMessage", message)

    async def show_typing(self, chat_id: int, topic_id: int) -> None:
        """Say that the bot is typing, for about 5 seconds."""
        await self._call(
            "sendChatAction",
            {"chat_id": chat_id, "message_thread_id": topic_id, "action": "typing"},
        )

    async def edit_buttons(self, chat_id: int, message_id: int, buttons: Buttons) -> None:
        await self._call(
            "editMessageReplyMarkup",
            {"chat_id": chat_id, "message_id": message_id, "reply_markup": _keyboard(buttons)},
        )

    async def answer_button(self, press_id: str, text: str) -> None:
        """Show `text` briefly to whoever pressed the button."""
        await self._call("answerCallbackQuery", {"callback_query_id": press_id, "text": text})

    async def get_updates(
        self, offset: int, kinds: Sequence[str], wait_seconds: int
    ) -> list[dict[str, Any]]:
        """What happened from the update `offset` on, waiting for it if there is nothing yet.
        The updates before `offset` are confirmed: Telegram forgets them."""
        return await self._call(
            "getUpdates",
            {"offset": offset, "allowed_updates": list(kinds), "timeout": wait_seconds},
            max_seconds=wait_seconds + 10,
        )

    async def _call(self, method: str, params: dict[str, Any], max_seconds: float = 30) -> Any:
        url = f"{API}/bot{self._token.get_secret_value()}/{method}"
        # The token is in the URL, so errors that may show it are not passed on.
        try:
            response = await self._client.post(url, json=params, timeout=max_seconds)
        except httpx.HTTPError as exc:
            raise TelegramUnavailable(f"{method} failed: {type(exc).__name__}") from None
        try:
            answer = response.json()
        except ValueError:
            answer = None
        if not isinstance(answer, dict):
            answer = {}
        if response.is_success and "result" in answer:
            return answer["result"]
        problem = f"{method} failed: {response.status_code} {answer.get('description', '')}"
        if response.status_code == 400:
            raise TelegramRejected(problem)
        retry_after = (answer.get("parameters") or {}).get("retry_after", 0)
        raise TelegramUnavailable(problem, retry_after)


class UpdateListener:
    """Hands what happens on Telegram to `handlers`, by kind of update. It asks for it (long
    polling), since Telegram cannot reach the app. Only one listener can run for each bot."""

    def __init__(
        self,
        telegram: TelegramClient,
        handlers: Mapping[str, Callable[[Any], Awaitable[None]]],
    ) -> None:
        self._telegram = telegram
        self._handlers = handlers
        self._offset = 0

    async def listen(self) -> None:
        """Handle updates until cancelled."""
        while True:
            try:
                await self.poll()
            except Exception as exc:
                logger.warning("Telegram updates wait: %s: %s", type(exc).__name__, exc)
                await asyncio.sleep(max(RETRY_SECONDS, getattr(exc, "retry_after", 0)))

    async def poll(self) -> None:
        """Wait for updates and handle them. One that fails is given again by the next call."""
        updates = await self._telegram.get_updates(self._offset, list(self._handlers), WAIT_SECONDS)
        for update in updates:
            for kind, handle in self._handlers.items():
                if kind in update:
                    await handle(update[kind])
            self._offset = update["update_id"] + 1


def _keyboard(buttons: Buttons) -> dict[str, Any]:
    return {
        "inline_keyboard": [[{"text": label, "callback_data": data} for label, data in buttons]]
    }
