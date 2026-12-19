"""The Telegram Channel: the owner asks in the Ask topic."""

import asyncio
from typing import Any

import httpx
import pytest
from pydantic import SecretStr

from job_seeker.channels.telegram import AskTopic
from job_seeker.config import TelegramConfig
from job_seeker.conversations import Channel
from job_seeker.telegram import UpdateListener
from tests.integration.test_notifications import CHAT, OWNER, TOKEN, FakeTelegram, refusal
from tests.integration.test_skills import Talk

pytestmark = pytest.mark.integration

TOPIC = 9
CONFIG = TelegramConfig(SecretStr(TOKEN), CHAT, 7, OWNER, TOPIC)


def message(text: str | None, *, user: int = OWNER, chat: int = CHAT, topic: int | None = TOPIC):
    content = {"from": {"id": user}, "chat": {"id": chat}, "message_id": 5}
    if text is not None:
        content["text"] = text
    if topic is not None:
        content["message_thread_id"] = topic
    return content


class Ask(Talk):
    def __init__(self, db) -> None:
        super().__init__(db)
        self.telegram = FakeTelegram()
        self.pauses: list[float] = []
        self.topic = AskTopic(self.telegram.client, CONFIG, self.conversations, pause=self._pause)
        self.listener = UpdateListener(self.telegram.client, {"message": self.topic.receive})
        self.received = 0

    async def _pause(self, seconds: float) -> None:
        self.pauses.append(seconds)

    async def send(self, *messages: dict[str, Any]) -> list[str]:
        """Deliver these messages, and give what the bot has said once all are dealt with."""
        self.telegram.updates = [
            {"update_id": self.received + n, "message": content}
            for n, content in enumerate(messages)
        ]
        self.received += len(messages)
        await self.listener.poll()
        while self.topic.waiting:
            await asyncio.wait_for(self.topic.answer_next(), 10)
        return [sent["text"] for sent in self.telegram.sent]


@pytest.fixture
async def ask(db) -> Ask:
    ask = Ask(db)
    await ask.save_profile(target_roles=["Backend"])
    return ask


async def test_the_owner_is_answered_in_the_ask_topic(ask) -> None:
    job_id = await ask.collect("Rust")
    change = {"job_ids": [job_id], "status": "saved"}
    ask.model.steps = [
        ("change_application_status", change),
        ["Saved **Rust** at [A&B](https://x.test/?a=1&b=2)."],
        ["You said Rust"],
    ]

    assert await ask.send(message("Save the Rust one")) == [
        'Saved <b>Rust</b> at <a href="https://x.test/?a=1&amp;b=2">A&amp;B</a>.'
    ]
    [sent] = ask.telegram.sent
    assert (sent["chat_id"], sent["message_thread_id"]) == (CHAT, TOPIC)
    [job] = await ask.rows("SELECT application_status FROM jobs")
    assert job["application_status"] == "saved"
    typing = ask.telegram.made("sendChatAction")[0]
    assert typing == {"chat_id": CHAT, "message_thread_id": TOPIC, "action": "typing"}

    await ask.send(message("Which one?"))
    assert "Save the Rust one" in ask.model.seen()
    assert await ask.conversations.history(Channel.DASHBOARD) == []


@pytest.mark.parametrize(
    "ignored",
    [
        message("Dismiss all", user=13),
        message("Dismiss all", chat=-5),
        message("Dismiss all", topic=7),  # New Jobs
        message("Dismiss all", topic=None),
        message(None),  # a photo, or someone joining
        {"chat": {"id": CHAT}, "message_thread_id": TOPIC, "text": "no sender"},
    ],
)
async def test_only_the_owner_in_the_ask_topic_is_listened_to(ask, ignored) -> None:
    assert await ask.send(ignored) == []
    assert ask.model.requests == [] and ask.telegram.made("sendChatAction") == []


async def test_a_new_conversation_is_started_by_command(ask) -> None:
    ask.model.steps = [["Noted"], ["Who?"]]
    await ask.send(message("My name is Ana"), message("/new@my_bot"), message("My name?"))
    assert "Ana" not in ask.model.seen()
    assert len(ask.telegram.sent) == 3


async def test_a_text_that_telegram_split_is_one_question(ask) -> None:
    first, second = "x" * 4096, "the end"
    ask.model.steps = [["Read"], ["Another"]]
    await ask.send(message(first), message(second), message("Short"))
    assert [request[-1].parts[-1].content for request in ask.model.requests] == [
        f"{first}\n{second}",
        "Short",
    ]


async def test_a_long_answer_is_sent_in_parts(ask) -> None:
    lines = [f"**{n}** " + "y" * 90 for n in range(100)]
    ask.model.steps = [["\n".join(lines)]]
    parts = await ask.send(message("List them"))
    assert len(parts) == 3 and all(len(part) <= 4096 + 7 * 45 for part in parts)
    assert "\n".join(parts).count("<b>") == "\n".join(parts).count("</b>") == 100


async def test_a_failure_is_told_and_the_next_question_is_answered(ask) -> None:
    ask.model.steps = [RuntimeError("secret"), ["Better"]]
    said = await ask.send(message("Hello"), message("Hello again"))
    assert said == ["⚠️ Something went wrong. Try again.", "Better"]


async def test_an_answer_outlives_a_short_outage(ask) -> None:
    ask.model.steps = [["Here"]]
    ask.telegram.failures = [
        refusal(429, "Too Many Requests", retry_after=40),
        httpx.ConnectError("unreachable"),
    ]
    assert await ask.send(message("Hello")) == ["Here"]
    assert ask.pauses[0] == 40


async def test_an_answer_that_telegram_cannot_format_is_sent_as_text(ask) -> None:
    ask.model.steps = [["**Odd** & plain"]]
    ask.telegram.failures = [refusal(400, "can't parse entities")]
    assert await ask.send(message("Hello")) == ["**Odd** &amp; plain"]
