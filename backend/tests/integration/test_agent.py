import json
from collections.abc import AsyncIterator
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
import pytest
from pydantic_ai.messages import ModelMessage, ModelResponse, TextPart, ToolCallPart
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pydantic_ai.models.openrouter import OpenRouterModel
from pydantic_ai.providers.openrouter import OpenRouterProvider
from pydantic_ai.usage import RequestUsage

from job_seeker.agent import AgentError
from job_seeker.agent.openrouter_agent import OpenRouterAgent
from job_seeker.api.app import create_app
from job_seeker.config import Settings
from job_seeker.db import execute, fetch_all
from job_seeker.profile import Profile
from job_seeker.spending import SpendCapReached, SpendLedger
from tests.conftest import serve

pytestmark = pytest.mark.integration

ART = ZoneInfo("America/Argentina/Buenos_Aires")


class StubModel:
    """Answers with `answers` in order (the last one repeats), each costing `cost`."""

    def __init__(self, *answers: dict | str, cost: str = "0.40") -> None:
        self.answers = list(answers)
        self.cost = Decimal(cost)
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

    def build(self, model_id: str) -> FunctionModel:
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
    return SpendLedger(db, ART, clock)


async def _calls(db) -> list[dict]:
    async with db.begin() as conn:
        return await fetch_all(conn, "SELECT * FROM model_calls ORDER BY id")


async def test_spend_cap_pauses_at_the_limit_and_resumes_the_next_day(db, ledger, clock) -> None:
    model = StubModel({"summary": "Backend engineer"})
    agent = OpenRouterAgent(db, ledger, model.build)

    for _ in range(3):  # 0.40, 0.80, 1.20: the third starts under the 1.00 cap
        await agent.draft_profile("cv", Profile())
    with pytest.raises(SpendCapReached):
        await agent.draft_profile("cv", Profile())
    assert model.calls == 3

    clock.now = datetime(2026, 12, 18, 23, 59, tzinfo=ART)
    assert (await ledger.today()).paused
    clock.now = datetime(2026, 12, 19, 0, 0, tzinfo=ART)
    await agent.draft_profile("cv", Profile())
    assert (await ledger.today()).today_usd == Decimal("0.40")


async def test_raising_the_cap_resumes_the_same_day(db, ledger) -> None:
    agent = OpenRouterAgent(db, ledger, StubModel({}, cost="1").build)
    await agent.draft_profile("cv", Profile())
    with pytest.raises(SpendCapReached):
        await agent.draft_profile("cv", Profile())

    async with db.begin() as conn:
        await execute(conn, "UPDATE settings SET daily_spend_cap_usd = 5")

    await agent.draft_profile("cv", Profile())


async def test_answers_the_agent_rejects_are_still_paid_for(db, ledger) -> None:
    invalid = {"years_of_experience": -1}
    model = StubModel(invalid, {"years_of_experience": 8}, cost="0.01")
    agent = OpenRouterAgent(db, ledger, model.build)

    assert (await agent.draft_profile("cv", Profile())).years_of_experience == 8
    assert len(await _calls(db)) == 2

    failing = OpenRouterAgent(db, ledger, StubModel(invalid, cost="0.01").build)
    with pytest.raises(AgentError):
        await failing.draft_profile("cv", Profile())
    assert len(await _calls(db)) == 4


async def test_an_openrouter_response_is_logged_with_the_cost_it_reports(db, ledger) -> None:
    import httpx2

    requests: list[dict] = []

    def handle(request: httpx2.Request) -> httpx2.Response:
        body = json.loads(request.content)
        requests.append(body)
        call = {
            "id": "call_1",
            "type": "function",
            "function": {
                "name": body["tools"][0]["function"]["name"],
                "arguments": json.dumps({"summary": "Backend engineer", "seniority": "senior"}),
            },
        }
        return httpx2.Response(
            200,
            json={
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
            },
        )

    client = httpx2.AsyncClient(transport=httpx2.MockTransport(handle))
    provider = OpenRouterProvider(api_key="test", http_client=client)
    agent = OpenRouterAgent(
        db, ledger, lambda model_id: OpenRouterModel(model_id, provider=provider)
    )

    profile = await agent.draft_profile("Ten years of Python", Profile(dealbreakers=["On-call"]))

    assert profile.seniority == "senior"
    assert "On-call" in json.dumps(requests[0]["messages"])
    [call] = await _calls(db)
    assert (call["operation"], call["model"]) == ("draft_profile", "deepseek/deepseek-v4.1-flash")
    assert (call["input_tokens"], call["output_tokens"]) == (1200, 300)
    assert call["cost_usd"] == Decimal("0.000204")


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
    ledger = SpendLedger(db, ART)
    settings = Settings(database_url=database_url, frontend_dist=Path("/nonexistent"))
    agent = OpenRouterAgent(db, ledger, StubModel({"summary": "x"}).build)
    async with serve(create_app(settings, agent)) as client:
        draft = {"text": "cv", "current": {}}
        assert (await client.post("/api/profile/draft", json=draft)).json()["summary"] == "x"

        await client.patch("/api/settings", json={"daily_spend_cap_usd": 0.4})
        refused = await client.post("/api/profile/draft", json=draft)
        spending = (await client.get("/api/spending")).json()

    assert refused.status_code == 429
    assert (spending["today_usd"], spending["cap_usd"], spending["paused"]) == (0.4, 0.4, True)
    assert [call["operation"] for call in spending["recent_calls"]] == ["draft_profile"]
