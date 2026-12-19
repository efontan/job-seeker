"""Embeddings of Jobs: making them in the background, what they cost, and searching with them."""

import json
from datetime import timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

import httpx2
import pytest
from pydantic import SecretStr

from job_seeker.agent import AgentError
from job_seeker.agent.openrouter_agent import (
    OpenRouterAgent,
    openrouter_embeddings,
    openrouter_models,
)
from job_seeker.agent.prices import PriceLimit
from job_seeker.events import OutboxPublisher
from job_seeker.jobs.embeddings import JobEmbedder
from job_seeker.spending import SpendCapReached, SpendLedger
from tests.integration.test_skills import Talk

pytestmark = pytest.mark.integration

ART = ZoneInfo("America/Argentina/Buenos_Aires")
SIZE = 1024  # of the column
TOPICS = ("payments", "games", "health")


async def price(_: str) -> PriceLimit:
    return PriceLimit(prompt=Decimal("0.00001"), completion=Decimal(0))


class Embeddings:
    """OpenRouter's embeddings endpoint. A text points where the topics it names do."""

    def __init__(self) -> None:
        self.requests: list[dict] = []
        self.status = 200
        self.without_usage = False

    def _handle(self, request: httpx2.Request) -> httpx2.Response:
        body = json.loads(request.content)
        self.requests.append(body)
        if self.status != 200:
            return httpx2.Response(self.status, json={"error": {"message": "no", "code": 1}})
        data = [
            {"object": "embedding", "index": n, "embedding": self._vector(text)}
            for n, text in enumerate(body["input"])
        ]
        if self.without_usage:
            return httpx2.Response(
                200, json={"object": "list", "model": body["model"], "data": data}
            )
        usage = {"prompt_tokens": 12, "total_tokens": 12, "cost": 0.0000012}
        answer = {"object": "list", "model": body["model"], "data": data[::-1], "usage": usage}
        return httpx2.Response(200, json=answer)

    def _vector(self, text: str) -> list[float]:
        topics = [0.1 + (topic in text.lower()) for topic in TOPICS]
        return topics + [0.0] * (SIZE - len(topics))

    def agent(self, db, model=None) -> OpenRouterAgent:
        client = httpx2.AsyncClient(transport=httpx2.MockTransport(self._handle))
        key = SecretStr("test")
        build = model.build if model else openrouter_models(key, client)
        return OpenRouterAgent(
            db,
            SpendLedger(db, OutboxPublisher(), ART),
            build,
            price,
            openrouter_embeddings(key, client),
        )


@pytest.fixture
def embeddings() -> Embeddings:
    return Embeddings()


async def test_jobs_are_found_by_meaning(db, embeddings) -> None:
    talk = Talk(db)
    agent = embeddings.agent(db, talk.model)
    talk.use(agent)
    games = await talk.collect("Engine developer, games")
    payments = await talk.collect("Ledger developer, payments")
    await talk.collect("Payments, closed", closed_at=talk.now)
    await JobEmbedder(db, agent).run_pending()
    not_embedded = await talk.collect("Just collected")

    [found] = await talk.say("Anything fintech?", ("search_jobs", {"meaning": "Payments"}))

    assert [job["id"] for job in found["jobs"]] == [payments, games, not_embedded]


async def test_each_job_is_embedded_once_for_what_it_costs(db, embeddings) -> None:
    talk = Talk(db)
    await talk.collect("Games")
    embedder = JobEmbedder(db, embeddings.agent(db))
    await embedder.run_pending()
    await embedder.run_pending()

    [request] = embeddings.requests
    assert request["provider"]["data_collection"] == "deny"
    assert request["provider"]["max_price"]["prompt"] == 10.0
    assert "Games" in request["input"][0] and "Acme" in request["input"][0]
    [call] = await talk.rows("SELECT * FROM model_calls")
    assert (call["operation"], call["input_tokens"]) == ("embed", 12)
    assert call["cost_usd"] == Decimal("0.0000012")


async def test_embedding_waits_longer_after_each_failure(db, embeddings) -> None:
    talk = Talk(db)
    await talk.collect("Games")
    embedder = JobEmbedder(db, embeddings.agent(db), clock=lambda: talk.now)
    embeddings.status = 429
    for _ in range(3):
        await embedder.run_pending()
    assert len(embeddings.requests) == 1
    talk.now += timedelta(minutes=1)
    await embedder.run_pending()
    talk.now += timedelta(minutes=1)
    await embedder.run_pending()
    assert len(embeddings.requests) == 2

    embeddings.status = 200
    talk.now += timedelta(hours=1)
    await embedder.run_pending()
    assert len(await talk.rows("SELECT job_id FROM job_embeddings")) == 1


async def test_an_embedding_of_unknown_cost_counts_as_the_most_it_could_be(db, embeddings) -> None:
    embeddings.without_usage = True
    await embeddings.agent(db).embed(["Games"])
    spent = await SpendLedger(db, OutboxPublisher(), ART).today()
    assert spent.today_usd == Decimal("0.00015")  # 5 bytes and the 10 tokens around them


async def test_embeddings_respect_the_spend_cap(db, embeddings) -> None:
    talk = Talk(db)
    await talk.execute("UPDATE settings SET daily_spend_cap_usd = 0")
    with pytest.raises(SpendCapReached):
        await embeddings.agent(db).embed(["Games"])
    assert embeddings.requests == []


async def test_a_failed_embedding_is_an_agent_error(db, embeddings) -> None:
    embeddings.status = 500
    with pytest.raises(AgentError):
        await embeddings.agent(db).embed(["Games"])
