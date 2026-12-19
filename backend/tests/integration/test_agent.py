import asyncio
import json
from collections.abc import AsyncIterator
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
import httpx2
import pytest
from pydantic import SecretStr
from pydantic_ai.messages import ModelMessage, ModelResponse, TextPart, ToolCallPart
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pydantic_ai.usage import RequestUsage

from job_seeker.agent import AgentError
from job_seeker.agent.openrouter_agent import OpenRouterAgent, openrouter_models
from job_seeker.agent.prices import OpenRouterPrices, PriceLimit
from job_seeker.api.app import create_app
from job_seeker.assessment.models import JobContent
from job_seeker.config import Settings
from job_seeker.db import execute, fetch_all
from job_seeker.events import OutboxPublisher
from job_seeker.profile import Profile
from job_seeker.spending import SpendCapReached, SpendLedger
from tests.conftest import serve

pytestmark = pytest.mark.integration

ART = ZoneInfo("America/Argentina/Buenos_Aires")


async def price(_: str) -> PriceLimit:
    """Makes every call reserve its 16,000 output tokens: $0.16."""
    return PriceLimit(prompt=Decimal(0), completion=Decimal("0.00001"))


class StubModel:
    """Answers with `answers` in order (the last one repeats), each costing `cost`."""

    def __init__(self, *answers: dict | str, cost: str | None = "0.40") -> None:
        self.answers = list(answers)
        self.cost = None if cost is None else Decimal(cost)
        self.calls = 0

    def respond(self, _: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        answer = self.answers[min(self.calls, len(self.answers) - 1)]
        self.calls += 1
        part = (
            TextPart(answer)
            if isinstance(answer, str)
            else ToolCallPart(info.output_tools[0].name, answer)
        )
        usage = RequestUsage(input_tokens=1000, output_tokens=200, cost=self.cost)
        return ModelResponse(parts=[part], usage=usage)

    def build(self, model_id: str, *, decision: bool = False) -> FunctionModel:
        return FunctionModel(self.respond, model_name=model_id)


class Clock:
    def __init__(self) -> None:
        self.now = datetime(2026, 12, 18, 22, 0, tzinfo=ART)  # already the 19th in UTC

    def __call__(self) -> datetime:
        return self.now


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def ledger(db, clock) -> SpendLedger:
    return SpendLedger(db, OutboxPublisher(), ART, clock)


async def _calls(db) -> list[dict]:
    async with db.begin() as conn:
        return await fetch_all(conn, "SELECT * FROM model_calls ORDER BY id")


async def test_spend_cap_pauses_at_the_limit_and_resumes_the_next_day(db, ledger, clock) -> None:
    model = StubModel({"summary": "Backend engineer"}, cost="0.15")
    agent = OpenRouterAgent(db, ledger, model.build, price)

    for _ in range(6):  # $0.90 of the $1.00 cap
        await agent.draft_profile("cv", Profile())
    with pytest.raises(SpendCapReached):  # it could cost $0.16
        await agent.draft_profile("cv", Profile())
    assert model.calls == 6

    clock.now = datetime(2026, 12, 18, 23, 59, tzinfo=ART)
    with pytest.raises(SpendCapReached):
        await agent.draft_profile("cv", Profile())
    clock.now = datetime(2026, 12, 19, 0, 0, tzinfo=ART)
    await agent.draft_profile("cv", Profile())
    assert (await ledger.today()).today_usd == Decimal("0.15")


async def test_calls_at_the_same_time_cannot_exceed_the_cap(db, ledger) -> None:
    model = StubModel({"summary": "x"}, cost="0.16")
    agent = OpenRouterAgent(db, ledger, model.build, price)

    results = await asyncio.gather(
        *(agent.draft_profile("cv", Profile()) for _ in range(20)), return_exceptions=True
    )

    assert sum(isinstance(result, SpendCapReached) for result in results) == 14
    assert model.calls == 6
    assert (await ledger.today()).today_usd == Decimal("0.96")


async def test_a_call_of_unknown_cost_counts_as_the_most_it_could_be(db, ledger) -> None:
    model = StubModel({"summary": "x"}, cost=None)
    await OpenRouterAgent(db, ledger, model.build, price).draft_profile("cv", Profile())

    assert (await ledger.today()).today_usd == Decimal("0.16")


async def test_raising_the_cap_resumes_the_same_day(db, ledger) -> None:
    agent = OpenRouterAgent(db, ledger, StubModel({}, cost="1").build, price)
    await agent.draft_profile("cv", Profile())
    with pytest.raises(SpendCapReached):
        await agent.draft_profile("cv", Profile())

    async with db.begin() as conn:
        await execute(conn, "UPDATE settings SET daily_spend_cap_usd = 5")

    await agent.draft_profile("cv", Profile())


async def test_answers_the_agent_rejects_are_still_paid_for(db, ledger) -> None:
    invalid = {"years_of_experience": -1}
    model = StubModel(invalid, {"years_of_experience": 8}, cost="0.01")
    agent = OpenRouterAgent(db, ledger, model.build, price)

    assert (await agent.draft_profile("cv", Profile())).years_of_experience == 8
    assert len(await _calls(db)) == 2

    failing = OpenRouterAgent(db, ledger, StubModel(invalid, cost="0.01").build, price)
    with pytest.raises(AgentError):
        await failing.draft_profile("cv", Profile())
    assert len(await _calls(db)) == 4


class FakeOpenRouter:
    """Answers OpenRouter's chat completions endpoint over a mocked transport."""

    def __init__(self, arguments: dict, status: int = 200) -> None:
        self.arguments = arguments
        self.status = status
        self.endless_reasoning = False
        self.requests: list[dict] = []

    def _handle(self, request: httpx2.Request) -> httpx2.Response:
        body = json.loads(request.content)
        self.requests.append(body)
        if self.status != 200:
            return httpx2.Response(self.status, json={"error": {"message": "no", "code": 1}})
        if self.endless_reasoning and body.get("reasoning") != {"enabled": False}:
            return httpx2.Response(200, json=self._cut_off(body))
        call = {
            "id": "call_1",
            "type": "function",
            "function": {
                "name": body["tools"][0]["function"]["name"],
                "arguments": json.dumps(self.arguments),
            },
        }
        answer = {
            "id": "gen-1",
            "object": "chat.completion",
            "created": 1797600000,
            "model": body["model"],
            "provider": "DeepSeek",
            "choices": [
                {
                    "index": 0,
                    "finish_reason": "tool_calls",
                    "native_finish_reason": "tool_calls",
                    "message": {"role": "assistant", "content": None, "tool_calls": [call]},
                }
            ],
            "usage": {
                "prompt_tokens": 1200,
                "completion_tokens": 300,
                "total_tokens": 1500,
                "cost": 0.000204,
            },
        }
        return httpx2.Response(200, json=answer)

    def _cut_off(self, body: dict) -> dict:
        return {
            "id": "gen-1",
            "object": "chat.completion",
            "created": 1797600000,
            "model": body["model"],
            "provider": "DeepSeek",
            "choices": [
                {
                    "index": 0,
                    "finish_reason": "length",
                    "native_finish_reason": "length",
                    "message": {"role": "assistant", "content": None, "reasoning": "Hmm, wait."},
                }
            ],
            "usage": {
                "prompt_tokens": 1200,
                "completion_tokens": 8000,
                "total_tokens": 9200,
                "cost": 0.005,
            },
        }

    def agent(self, db, ledger) -> OpenRouterAgent:
        client = httpx2.AsyncClient(transport=httpx2.MockTransport(self._handle))
        return OpenRouterAgent(db, ledger, openrouter_models(SecretStr("test"), client), price)


async def test_an_openrouter_response_is_logged_with_the_cost_it_reports(db, ledger) -> None:
    openrouter = FakeOpenRouter({"summary": "Backend engineer", "seniority": "senior"})

    profile = await openrouter.agent(db, ledger).draft_profile(
        "Ten years of Python", Profile(dealbreakers=["On-call"])
    )

    assert profile.seniority == "senior"
    [request] = openrouter.requests
    assert "On-call" in json.dumps(request["messages"])
    # The CV only goes to providers that don't keep it, for no more than was reserved.
    assert request["provider"]["data_collection"] == "deny"
    assert request["provider"]["ignore"] == ["wafer"]
    assert request["provider"]["max_price"] == {
        "prompt": 0.0,
        "completion": 10.0,
        "request": 0.0,
    }
    assert 16_000 in (request.get("max_tokens"), request.get("max_completion_tokens"))
    [call] = await _calls(db)
    assert (call["operation"], call["model"]) == ("draft_profile", "deepseek/deepseek-v4.1-flash")
    assert (call["input_tokens"], call["output_tokens"]) == (1200, 300)
    assert call["cost_usd"] == Decimal("0.000204")


@pytest.mark.parametrize(("status", "counted"), [(429, "0"), (500, "0.16")])
async def test_a_failed_call_is_made_once_and_counts_if_it_may_be_billed(
    db, ledger, status, counted
) -> None:
    openrouter = FakeOpenRouter({}, status)

    with pytest.raises(AgentError):
        await openrouter.agent(db, ledger).draft_profile("cv", Profile())

    assert len(openrouter.requests) == 1
    assert (await ledger.today()).today_usd == Decimal(counted)


def _stream(request: httpx2.Request) -> httpx2.Response:
    """A streamed answer, with the cost in its last event as OpenRouter sends it."""
    body = json.loads(request.content)
    assert body["stream"] is True
    common = {
        "id": "gen-1",
        "object": "chat.completion.chunk",
        "created": 1797600000,
        "model": body["model"],
        "provider": "DeepSeek",
    }
    usage = {"prompt_tokens": 900, "completion_tokens": 2, "total_tokens": 902, "cost": 0.0003}
    events = [
        {"choices": [{"index": 0, "delta": {"role": "assistant", "content": "Hello"}}]},
        {"choices": [{"index": 0, "delta": {"content": " you"}, "finish_reason": "stop"}]},
        {"choices": [], "usage": usage},
    ]
    lines = [f"data: {json.dumps(common | event)}\n\n" for event in events]
    return httpx2.Response(
        200,
        text="".join([*lines, "data: [DONE]\n\n"]),
        headers={"content-type": "text/event-stream"},
    )


async def _chat(agent: OpenRouterAgent) -> list:
    return [event async for event in agent.chat("Hi", instructions="", skills=[], memory=[])]


async def test_a_streamed_answer_is_logged_with_the_cost_it_reports(db, ledger) -> None:
    client = httpx2.AsyncClient(transport=httpx2.MockTransport(_stream))
    agent = OpenRouterAgent(db, ledger, openrouter_models(SecretStr("test"), client), price)

    *pieces, finished = await _chat(agent)

    assert [piece.text for piece in pieces] == ["Hello", " you"]
    assert finished.answer == "Hello you"
    [call] = await _calls(db)
    assert (call["operation"], call["input_tokens"], call["output_tokens"]) == ("chat", 900, 2)
    assert call["cost_usd"] == Decimal("0.0003")


@pytest.mark.parametrize(("status", "counted"), [(429, "0"), (500, "0.16")])
async def test_a_stream_that_never_starts_counts_if_it_may_be_billed(
    db, ledger, status, counted
) -> None:
    openrouter = FakeOpenRouter({}, status)
    with pytest.raises(AgentError):
        await _chat(openrouter.agent(db, ledger))
    assert (await ledger.today()).today_usd == Decimal(counted)


async def test_the_spend_cap_stops_a_conversation(db, ledger) -> None:
    async with db.begin() as conn:
        await execute(conn, "UPDATE settings SET daily_spend_cap_usd = 0.1")
    openrouter = FakeOpenRouter({})
    with pytest.raises(SpendCapReached):
        await _chat(openrouter.agent(db, ledger))
    assert openrouter.requests == []


async def test_failures_do_not_log_the_owners_data(db, ledger, caplog) -> None:
    openrouter = FakeOpenRouter({"summary": ["private answer"]})

    with pytest.raises(AgentError) as error:
        await openrouter.agent(db, ledger).draft_profile("private cv", Profile())

    assert "draft_profile failed" in caplog.text
    assert "private" not in caplog.text + str(error.value)


async def test_models_without_a_known_price_are_refused() -> None:
    catalog = {
        "data": [
            {"id": "a/fixed", "pricing": {"prompt": "0.000001", "completion": "0.000002"}},
            {"id": "a/router", "pricing": {"prompt": "-1", "completion": "-1"}},
            {"id": "a/blank", "pricing": {}},
            {"id": "a/fee", "pricing": {"prompt": "0", "completion": "0", "request": "0.001"}},
        ]
    }
    online = True

    def handle(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=catalog) if online else httpx.Response(503)

    def prices() -> OpenRouterPrices:
        return OpenRouterPrices(lambda: httpx.AsyncClient(transport=httpx.MockTransport(handle)))

    assert (await prices()("a/fixed")).max_cost(1000, 100) == Decimal("0.0048")  # 4x the price
    assert (await prices()("a/fee")).max_cost(1000, 100) == Decimal("0.004")
    for model_id in ("a/router", "a/blank", "a/missing"):
        with pytest.raises(AgentError):
            await prices()(model_id)
    online = False
    with pytest.raises(AgentError):
        await prices()("a/fixed")


@pytest.fixture
async def client(db, ledger, database_url) -> AsyncIterator[httpx.AsyncClient]:
    settings = Settings(
        database_url=database_url, frontend_dist=Path("/nonexistent"), openrouter_api_key=None
    )
    async with serve(create_app(settings)) as client:
        yield client


async def test_saving_the_profile_creates_a_version_only_when_it_changed(client) -> None:
    empty = (await client.get("/api/profile")).json()
    assert empty["id"] is None
    assert empty["profile"]["eligibility"]["hybrid_city"] == "Buenos Aires (CABA/AMBA)"

    first = (await client.put("/api/profile", json={"target_roles": [" Backend "]})).json()
    again = (await client.put("/api/profile", json=first["profile"])).json()
    second = (await client.put("/api/profile", json={"target_roles": ["Platform"]})).json()

    assert first["profile"]["target_roles"] == ["Backend"]
    assert again["id"] == first["id"]
    assert second["id"] != first["id"]
    assert (await client.get("/api/profile")).json()["id"] == second["id"]
    versions = (await client.get("/api/profile/versions")).json()
    assert [v["profile"]["target_roles"] for v in versions] == [["Platform"], ["Backend"]]


async def test_without_an_api_key_drafting_explains_what_to_do(client) -> None:
    response = await client.post("/api/profile/draft", json={"text": "cv", "current": {}})

    assert response.status_code == 503
    assert "OPENROUTER_API_KEY" in response.json()["detail"]
    assert (await client.get("/api/settings")).json()["agent_configured"] is False


async def test_a_reached_cap_is_reported_to_the_dashboard(db, database_url) -> None:
    ledger = SpendLedger(db, OutboxPublisher(), ART)
    settings = Settings(database_url=database_url, frontend_dist=Path("/nonexistent"))
    agent = OpenRouterAgent(db, ledger, StubModel({"summary": "x"}).build, price)
    async with serve(create_app(settings, agent)) as client:
        draft = {"text": "cv", "current": {}}
        assert (await client.post("/api/profile/draft", json=draft)).json()["summary"] == "x"

        await client.patch("/api/settings", json={"daily_spend_cap_usd": 0.4})
        refused = await client.post("/api/profile/draft", json=draft)
        spending = (await client.get("/api/spending")).json()

    assert refused.status_code == 429
    assert (spending["today_usd"], spending["cap_usd"], spending["paused"]) == (0.4, 0.4, True)
    assert [call["operation"] for call in spending["recent_calls"]] == ["draft_profile"]


@pytest.mark.parametrize(
    "profile",
    [
        {"summary": "NUL \0"},
        {"summary": "x" * 5001},
        {"target_roles": ["x"] * 101},
        {"technologies": [{"name": "x" * 201}]},
    ],
)
async def test_unusable_profiles_are_rejected(client, profile) -> None:
    assert (await client.put("/api/profile", json=profile)).status_code == 422
    draft = {"text": "cv", "current": profile}
    assert (await client.post("/api/profile/draft", json=draft)).status_code == 422


JOB = JobContent(
    title="Backend Engineer",
    company="Acme",
    location="Remote (LATAM)",
    description="<style>p{}</style><p>Python &amp; Go</p><ul><li>On-call</li></ul>",
)
PROFILE = Profile(
    target_roles=["Platform"],
    work_history=[{"company": "Initech", "title": "Engineer"}],
    eligibility={"remote_regions": ["Argentina"]},
)


async def test_triage_asks_the_decision_model_for_probabilities(db, ledger) -> None:
    requests = []

    def handle(request: httpx2.Request) -> httpx2.Response:
        body = json.loads(request.content)
        requests.append(body)
        answer = {
            "id": "gen-dec-1",
            "model": body["model"],
            "answers": {
                name: {"type": "noul", "noul": 0.1 * n, "confidence": 0.9}
                for n, name in enumerate(body["questions"], start=1)
            },
            "usage": {"input_tokens": 900, "output_tokens": 0, "cost": 0.0000189},
        }
        return httpx2.Response(200, json=answer)

    client = httpx2.AsyncClient(transport=httpx2.MockTransport(handle))
    models = openrouter_models(SecretStr("test"), client)
    agent = OpenRouterAgent(db, ledger, models, price)

    probabilities, model_id = await agent.triage(JOB, PROFILE)

    assert model_id == "typesafe/jev-1.16"
    assert probabilities.profession == pytest.approx(0.1)
    assert probabilities.match == pytest.approx(0.4)
    [request] = requests
    assert {question["type"] for question in request["questions"].values()} == {"noul"}
    assert "Python & Go" in request["state"] and "<" not in request["state"]
    assert "Platform" in request["state"] and "Argentina" in request["state"]
    assert "Initech" not in request["state"]  # only what the questions need
    assert request["provider"]["data_collection"] == "deny"
    [call] = await _calls(db)
    assert (call["operation"], call["cost_usd"]) == ("triage", Decimal("0.0000189"))


async def test_evaluate_measures_the_job_against_the_profile(db, ledger) -> None:
    openrouter = FakeOpenRouter(
        {
            "facts": {"stack": ["Python", "Go"], "company_origin": None},
            "location_eligible": True,
            "company_origin_accepted": None,
            "match_score": 74,
            "rationale": "Fits the platform role.",
        }
    )

    evaluation, model_id = await openrouter.agent(db, ledger).evaluate(JOB, PROFILE)

    assert model_id == "deepseek/deepseek-v4.1-flash"
    assert evaluation.match_score == 74
    assert evaluation.eligible and evaluation.origin_unknown
    messages = json.dumps(openrouter.requests[0]["messages"])
    assert "Python & Go" in messages and "Initech" in messages
    assert [call["operation"] for call in await _calls(db)] == ["evaluate"]


async def test_an_evaluation_that_reasons_without_end_is_asked_again_without_it(db, ledger) -> None:
    openrouter = FakeOpenRouter(
        {
            "facts": {},
            "location_eligible": True,
            "company_origin_accepted": None,
            "match_score": 60,
            "rationale": "Fits in part.",
        }
    )
    openrouter.endless_reasoning = True

    evaluation, _ = await openrouter.agent(db, ledger).evaluate(JOB, PROFILE)

    assert evaluation.match_score == 60
    first, second = openrouter.requests
    assert 8_000 in (first.get("max_tokens"), first.get("max_completion_tokens"))
    assert 8_000 in (second.get("max_tokens"), second.get("max_completion_tokens"))
    assert second["provider"] == first["provider"]  # still private, still within the price
    # Both were paid for.
    assert sorted(c["cost_usd"] for c in await _calls(db)) == [
        Decimal("0.000204"),
        Decimal("0.005"),
    ]
