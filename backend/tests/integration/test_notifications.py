import json
import traceback
from datetime import UTC, timedelta
from decimal import Decimal
from typing import Any
from unittest.mock import AsyncMock

import httpx
import pytest
from pydantic import SecretStr

from job_seeker.app_settings.queries import TRIAGE_THRESHOLDS, update_settings
from job_seeker.assessment.models import JobFacts
from job_seeker.collection.runs import fail_interrupted_runs
from job_seeker.config import Settings, TelegramConfig
from job_seeker.db import Database
from job_seeker.events import (
    CollectionRunFinished,
    JobEvaluated,
    OutboxConsumer,
    OutboxPublisher,
    SpendCapHit,
)
from job_seeker.notifications.buttons import MatchButtons
from job_seeker.notifications.service import Notifier
from job_seeker.spending import SpendCapReached, SpendLedger
from job_seeker.telegram import TelegramClient, TelegramUnavailable, UpdateListener
from job_seeker.worker.__main__ import tick
from tests.integration.test_assessment import Pipeline, evaluation

pytestmark = pytest.mark.integration

TOKEN = "123:secret"
OWNER = 42
CHAT = -1001
CONFIG = TelegramConfig(SecretStr(TOKEN), CHAT, 7, OWNER)


class FakeTelegram:
    """The Bot API. `failures` are what the next sends get instead of an answer."""

    def __init__(self) -> None:
        self.sent: list[dict[str, Any]] = []
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.failures: list[Exception | httpx.Response] = []
        self.down = False
        self.no_answer_to: set[str] = set()
        self.updates: list[dict[str, Any]] = []
        self.http = httpx.AsyncClient(transport=httpx.MockTransport(self._answer))
        self.client = TelegramClient(self.http, SecretStr(TOKEN))

    def _answer(self, request: httpx.Request) -> httpx.Response:
        method = request.url.path.removeprefix(f"/bot{TOKEN}/")
        params = json.loads(request.content)
        if self.down or method in self.no_answer_to:
            raise httpx.ConnectError("unreachable", request=request)
        self.calls.append((method, params))
        result: Any = True
        if method == "sendMessage":
            if self.failures:
                failure = self.failures.pop(0)
                if isinstance(failure, Exception):
                    raise failure
                return failure
            self.sent.append(params)
            result = {"message_id": len(self.sent)}
        elif method == "getUpdates":
            offset = params.get("offset", 0)
            result = [update for update in self.updates if update["update_id"] >= offset]
        return httpx.Response(200, json={"ok": True, "result": result})

    def made(self, method: str) -> list[dict[str, Any]]:
        return [params for called, params in self.calls if called == method]


def refusal(status: int, description: str, **parameters: Any) -> httpx.Response:
    body = {"ok": False, "description": description, "parameters": parameters}
    return httpx.Response(status, json=body)


class Harness(Pipeline):
    def __init__(self, db: Database) -> None:
        super().__init__(db)
        self.telegram = FakeTelegram()
        self.pauses: list[float] = []
        self.restart()

    def restart(self) -> None:
        async def pause(seconds: float) -> None:
            self.pauses.append(seconds)

        self.notifier = Notifier(
            self.db,
            self.telegram.client,
            CONFIG,
            OutboxConsumer(self.db, "match_notifications", JobEvaluated, from_now=True),
            OutboxConsumer(self.db, "run_alerts", CollectionRunFinished, from_now=True),
            OutboxConsumer(self.db, "spend_cap_alerts", SpendCapHit, from_now=True),
            clock=lambda: self.now,
            pause=pause,
        )

    async def notify(self) -> None:
        await self.service.run_pending()
        await self.notifier.run_pending()

    def announced(self) -> list[str]:
        """The titles of the Jobs announced, in order."""
        return [message["text"].split("</b>")[0].split(">")[-1] for message in self.matches()]

    def matches(self) -> list[dict[str, Any]]:
        return [message for message in self.telegram.sent if "reply_markup" in message]

    def alerts(self) -> list[str]:
        return [m["text"] for m in self.telegram.sent if "reply_markup" not in m]

    async def publish(self, event: Any) -> None:
        async with self.db.begin() as conn:
            await OutboxPublisher().publish(conn, event)


@pytest.fixture
async def harness(db) -> Harness:
    harness = Harness(db)
    await harness.save_profile(target_roles=["Backend"])
    await harness.notifier.run_pending()  # Telegram is connected
    return harness


async def test_a_match_is_announced_with_what_it_takes_to_decide(harness) -> None:
    job_id = await harness.collect("C++ <Backend> & more")
    await harness.list_on_sources(job_id, "senior")
    harness.agent.evaluations["C++ <Backend> & more"] = evaluation(
        facts=JobFacts(
            employment_type="contractor",
            remote_policy="remote",
            salary_min=5000,
            salary_max=7000.5,
            salary_currency="USD",
            salary_period="month",
        ),
        rationale="Fits <well>. " + "x" * 4900,
    )
    await harness.notify()

    [message] = harness.telegram.sent
    text = message["text"]
    assert (message["chat_id"], message["message_thread_id"]) == (CHAT, 7)
    assert '<a href="https://x.test"><b>C++ &lt;Backend&gt; &amp; more</b></a>' in text
    for part in (
        "Acme",
        "Remote (LATAM)",
        "USD 5,000–7,000.50 per month",
        "82",
        "Fits &lt;well&gt;.",
        "origin unknown",
        "Contractor",
    ):
        assert part in text
    assert len(text) < 4096
    assert message["reply_markup"]["inline_keyboard"] == [
        [
            {"text": "Save", "callback_data": f"save:{job_id}"},
            {"text": "Dismiss", "callback_data": f"dismiss:{job_id}"},
        ]
    ]


async def test_what_a_job_does_not_say_is_left_out(harness) -> None:
    await harness.collect("Backend Engineer", is_manual=True)  # pasted, so without a URL
    await harness.notify()
    [message] = harness.telegram.sent
    assert "<a " not in message["text"]
    assert "None" not in message["text"] and "per " not in message["text"]


async def test_a_job_is_announced_once_however_often_it_is_evaluated(harness) -> None:
    harness.agent.evaluations["Grows"] = evaluation(match_score=69)
    await harness.collect("Steady")
    await harness.collect("Grows")
    await harness.notify()
    assert harness.announced() == ["Steady"]

    harness.agent.evaluations["Grows"] = evaluation(match_score=70)
    for role in ("Platform", "Data"):
        await harness.save_profile(target_roles=[role])
        await harness.reevaluate()
        await harness.notify()
    assert harness.announced() == ["Steady", "Grows"]


async def test_only_jobs_worth_the_owners_attention_are_announced(harness) -> None:
    harness.agent.evaluations = {
        "Ineligible": evaluation(location_eligible=False),
        "Poor": evaluation(match_score=50),
    }
    for title in ("Ineligible", "Poor", "Good"):
        await harness.collect(title)
    await harness.collect("Saved", application_status="saved")
    await harness.collect("By hand", is_manual=True)
    await harness.notify()
    assert sorted(harness.announced()) == ["By hand", "Good"]


async def test_the_threshold_is_the_owners(harness) -> None:
    await harness.execute("UPDATE settings SET notification_threshold = 83")
    await harness.collect("Scores 82")
    await harness.notify()
    assert harness.announced() == []


async def test_evaluations_from_before_telegram_was_connected_are_not_announced(db) -> None:
    harness = Harness(db)
    await harness.save_profile(target_roles=["Backend"])
    await harness.collect("Before")
    await harness.notify()
    await harness.collect("After")
    await harness.notify()
    assert harness.announced() == ["After"]


async def test_an_outage_loses_and_repeats_nothing(harness) -> None:
    await harness.collect("Before")
    await harness.notify()
    harness.telegram.down = True
    await harness.collect("During 1")
    await harness.notify()
    closed = await harness.collect("Closes meanwhile")
    await harness.publish(CollectionRunFinished(5, "failed"))
    await harness.notify()
    harness.restart()  # the worker too
    await harness.collect("During 2")
    await harness.notify()
    await harness.execute(f"UPDATE jobs SET closed_at = now() WHERE id = {closed}")

    harness.telegram.down = False
    harness.now += timedelta(minutes=20)
    await harness.notify()
    await harness.notify()
    assert harness.announced() == ["Before", "During 1", "During 2"]
    assert len(harness.alerts()) == 1


async def test_a_message_that_may_not_have_arrived_is_sent_again(harness) -> None:
    await harness.collect("Backend Engineer")
    harness.telegram.failures = [httpx.ReadTimeout("no answer")]
    await harness.notify()
    assert harness.announced() == []
    harness.now += timedelta(minutes=1)
    await harness.notify()
    assert harness.announced() == ["Backend Engineer"]


async def test_attempts_get_further_apart_while_telegram_does_not_answer(harness) -> None:
    await harness.collect("Backend Engineer")
    harness.telegram.failures = [httpx.ReadTimeout("no answer")] * 100
    for _ in range(4 * 60):  # an hour, looking every 15 seconds
        await harness.notify()
        harness.now += timedelta(seconds=15)
    assert len(harness.telegram.made("sendMessage")) <= 10


async def test_what_waits_follows_its_latest_evaluation_not_later_settings(harness) -> None:
    harness.telegram.down = True
    await harness.collect("Stays")
    await harness.collect("Drops")
    await harness.notify()
    await harness.execute("UPDATE settings SET notification_threshold = 83")
    harness.agent.evaluations = {"Drops": evaluation(match_score=60)}
    await harness.execute("UPDATE jobs SET application_status = 'saved' WHERE title = 'Stays'")
    await harness.save_profile(target_roles=["Platform"])
    await harness.execute(
        "INSERT INTO pending_assessments (job_id, step)"
        " SELECT id, 'evaluation' FROM jobs WHERE title = 'Drops'"
    )
    await harness.notify()
    await harness.execute("UPDATE jobs SET application_status = NULL")
    await harness.execute("UPDATE settings SET notification_threshold = 10")

    harness.telegram.down = False
    harness.now += timedelta(minutes=20)
    await harness.notify()
    assert harness.announced() == ["Stays"]


async def test_it_waits_as_long_as_telegram_asks(harness) -> None:
    for n in range(3):
        await harness.collect(f"Job {n}")
    harness.telegram.failures = [refusal(429, "Too Many Requests", retry_after=60)]
    await harness.notify()
    harness.now += timedelta(seconds=59)
    await harness.notify()
    assert len(harness.telegram.made("sendMessage")) == 1

    harness.now += timedelta(seconds=2)
    await harness.notify()
    assert len(harness.announced()) == 3
    assert harness.pauses and min(harness.pauses) >= 3  # 20 messages a minute at most


async def test_a_rejected_message_waits_without_holding_up_the_rest(harness) -> None:
    for n in range(3):
        await harness.collect(f"Job {n}")
    harness.telegram.failures = [refusal(400, "Bad Request: can't parse entities")]
    await harness.notify()
    await harness.notify()
    assert len(harness.announced()) == 2
    harness.now += timedelta(hours=2)
    await harness.notify()
    assert len(harness.announced()) == 3


@pytest.mark.parametrize(
    "failure",
    [httpx.ConnectError(f"/bot{TOKEN}/"), refusal(401, "Unauthorized"), httpx.Response(502)],
)
async def test_errors_never_show_the_token(failure) -> None:
    telegram = FakeTelegram()
    telegram.failures = [failure]
    with pytest.raises(TelegramUnavailable) as caught:
        await telegram.client.send_message(CHAT, 7, "hi")
    assert TOKEN not in "".join(traceback.format_exception(caught.value))


async def test_failed_runs_are_told_but_partial_ones_are_not(harness) -> None:
    await harness.publish(CollectionRunFinished(1, "succeeded"))
    await harness.publish(CollectionRunFinished(2, "partial"))
    await harness.notify()
    assert harness.alerts() == []

    await harness.publish(CollectionRunFinished(3, "failed"))
    await harness.execute(
        "INSERT INTO collection_runs (trigger, status) VALUES ('manual', 'running')"
    )
    async with harness.db.begin() as conn:
        await fail_interrupted_runs(conn, OutboxPublisher(), harness.now)
    await harness.notify()
    [alert] = harness.alerts()  # one message for both
    assert "Collection Run 3" in alert and "Collection Run 1 " in alert


async def test_the_spend_cap_is_told_once_a_day_and_again_after_it_changes(harness) -> None:
    """Whatever the call was for: a Job to assess or a question to the Agent."""
    ledger = SpendLedger(harness.db, OutboxPublisher(), UTC, lambda: harness.now)

    async def refuse() -> None:
        with pytest.raises(SpendCapReached):
            await ledger.reserve(operation="chat", model="a/model", max_cost_usd=Decimal(5))
        await harness.notify()

    await ledger.reserve(operation="chat", model="a/model", max_cost_usd=Decimal("0.98"))
    for _ in range(3):
        await refuse()
    [alert] = harness.alerts()
    assert "$1.00" in alert and "$0.98" in alert

    async def save_cap(cap: Decimal) -> None:
        kept = dict.fromkeys(
            (
                "collection_time",
                "daily_evaluation_limit",
                "min_seniority",
                "notification_threshold",
                "agent_model",
                "triage_model",
                *TRIAGE_THRESHOLDS,
            )
        )
        async with harness.db.begin() as conn:
            await update_settings(conn, {**kept, "daily_spend_cap_usd": cap})

    await save_cap(Decimal("1.00"))  # the same
    await refuse()
    assert len(harness.alerts()) == 1
    await save_cap(Decimal("2.00"))
    await refuse()
    assert len(harness.alerts()) == 2
    harness.now += timedelta(days=1)
    await refuse()
    assert len(harness.alerts()) == 3


def press(update_id: int, data: str, user: int = OWNER, chat: int = CHAT) -> dict[str, Any]:
    return {
        "update_id": update_id,
        "callback_query": {
            "id": f"press-{update_id}",
            "from": {"id": user},
            "data": data,
            "message": {"message_id": 9, "chat": {"id": chat}},
        },
    }


class Buttons(Harness):
    async def press(self, *updates: dict[str, Any]) -> None:
        self.telegram.updates = list(updates)
        await self.listener().poll()

    def listener(self) -> UpdateListener:
        buttons = MatchButtons(self.db, self.telegram.client, CONFIG)
        return UpdateListener(self.telegram.client, {"callback_query": buttons.handle})

    async def status(self, job_id: int) -> str | None:
        [job] = await self.rows(f"SELECT application_status FROM jobs WHERE id = {job_id}")
        return job["application_status"]


async def test_buttons_change_the_application_status(db) -> None:
    buttons = Buttons(db)
    job_id = await buttons.collect("Backend Engineer")
    await buttons.press(press(1, f"save:{job_id}"))
    assert await buttons.status(job_id) == "saved"
    [answer] = buttons.telegram.made("answerCallbackQuery")
    assert answer == {"callback_query_id": "press-1", "text": "Saved"}
    [edit] = buttons.telegram.made("editMessageReplyMarkup")
    assert [b["text"] for b in edit["reply_markup"]["inline_keyboard"][0]] == ["✓ Saved", "Dismiss"]

    await buttons.press(press(2, f"dismiss:{job_id}"))  # a change of mind
    assert await buttons.status(job_id) == "dismissed"


async def test_buttons_never_undo_an_application(db) -> None:
    buttons = Buttons(db)
    job_id = await buttons.collect("Backend Engineer", application_status="applied")
    await buttons.press(press(1, f"dismiss:{job_id}"))
    assert await buttons.status(job_id) == "applied"
    assert "Applied" in buttons.telegram.made("answerCallbackQuery")[0]["text"]


async def test_only_the_owner_can_press_and_nonsense_is_skipped(db) -> None:
    buttons = Buttons(db)
    job_id = await buttons.collect("Backend Engineer")
    await buttons.press(
        press(1, f"save:{job_id}", user=666),
        press(2, f"save:{job_id}", chat=666),
        press(3, "save:x"),
        press(4, "save:99999999999999"),
        {"update_id": 5, "callback_query": {}},
        {"update_id": 6},
        press(7, f"dismiss:{job_id}"),
    )
    assert await buttons.status(job_id) == "dismissed"


async def test_a_press_is_confirmed_only_once_handled(db) -> None:
    buttons = Buttons(db)
    job_id = await buttons.collect("Backend Engineer")
    buttons.telegram.updates = [press(1, f"save:{job_id}")]
    listener = buttons.listener()
    await buttons.execute("ALTER TABLE jobs RENAME TO jobs_away")
    try:
        with pytest.raises(Exception, match="jobs"):
            await listener.poll()
    finally:
        await buttons.execute("ALTER TABLE jobs_away RENAME TO jobs")
    await listener.poll()
    assert await buttons.status(job_id) == "saved"
    await listener.poll()
    assert buttons.telegram.made("getUpdates")[-1]["offset"] == 2


async def test_a_press_is_not_repeated_when_showing_it_fails(db) -> None:
    buttons = Buttons(db)
    job_id = await buttons.collect("Backend Engineer")
    buttons.telegram.updates = [press(1, f"save:{job_id}")]
    listener = buttons.listener()
    buttons.telegram.no_answer_to = {"answerCallbackQuery", "editMessageReplyMarkup"}
    await listener.poll()
    await buttons.execute("UPDATE jobs SET application_status = 'dismissed'")
    await listener.poll()
    assert await buttons.status(job_id) == "dismissed"


async def test_a_run_cut_short_is_told_and_does_not_block_the_next(harness) -> None:
    class Broken:
        async def run(self, run_id: int) -> None:
            raise ConnectionError("the database went away")

    await harness.execute(
        "INSERT INTO collection_runs (trigger, status) VALUES ('manual', 'requested')"
    )
    with pytest.raises(ConnectionError):
        await tick(Settings(), harness.db, Broken())
    await tick(Settings(), harness.db, AsyncMock())
    await harness.notify()
    assert "Collection Run 1 failed" in harness.alerts()[0]
    assert await harness.rows("SELECT 1 FROM collection_runs WHERE status = 'running'") == []


def test_telegram_needs_every_setting() -> None:
    values = {
        "telegram_bot_token": TOKEN,
        "telegram_chat_id": str(CHAT),
        "telegram_new_jobs_topic_id": "7",
        "telegram_owner_id": "42",
    }
    assert Settings(**values).telegram == CONFIG
    partial = Settings(**{**values, "telegram_owner_id": ""})
    assert partial.telegram is None
    assert partial.missing_for_telegram == ["TELEGRAM_OWNER_ID"]


async def test_start_ends_the_waits_of_rejected_messages(harness) -> None:
    await harness.collect("Backend Engineer")
    harness.telegram.failures = [refusal(400, "Bad Request: message thread not found")]
    await harness.notify()
    await harness.notifier.retry_now()
    await harness.notify()
    assert harness.announced() == ["Backend Engineer"]
