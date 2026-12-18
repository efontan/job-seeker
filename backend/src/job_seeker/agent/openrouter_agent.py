"""The Agent implemented with PydanticAI over OpenRouter."""

import logging
from collections.abc import Awaitable, Callable

import httpx2
from openai import AsyncOpenAI
from pydantic import SecretStr
from pydantic_ai import Agent as PydanticAgent
from pydantic_ai.exceptions import AgentRunError
from pydantic_ai.models import Model
from pydantic_ai.models.openrouter import OpenRouterModel, OpenRouterModelSettings
from pydantic_ai.providers.openrouter import OpenRouterProvider

from job_seeker.agent.interface import AgentError, AgentNotConfigured
from job_seeker.agent.metering import MeteredModel
from job_seeker.agent.prices import PriceLimit
from job_seeker.db import Database, fetch_one
from job_seeker.profile import Profile
from job_seeker.spending import SpendLedger

logger = logging.getLogger(__name__)

BASE_URL = "https://openrouter.ai/api/v1"
REQUEST_TIMEOUT_SECONDS = 120
MAX_OUTPUT_TOKENS = 16_000

DRAFT_PROFILE = """\
You turn what a software engineer writes about themselves into a structured Profile used to
match them with jobs.

- Start from the current Profile and return it complete, updated with the new text. Keep
  everything the text does not contradict.
- Use only what the text says. Leave a field empty rather than guess, and never invent
  proficiency, salary or preferences.
- Change the eligibility criteria only if the text explicitly asks for it.
- Write in English, whatever the language of the text.
"""


def openrouter_models(
    api_key: SecretStr | None, http_client: httpx2.AsyncClient | None = None
) -> Callable[[str], Model]:
    """Builds the OpenRouter model with a given id."""
    if api_key is None or not api_key.get_secret_value():

        def not_configured(_: str) -> Model:
            raise AgentNotConfigured("Set OPENROUTER_API_KEY in .env and restart to use the Agent.")

        return not_configured

    # The client's own retries would be calls the spend ledger never hears about.
    client = AsyncOpenAI(
        api_key=api_key.get_secret_value(),
        base_url=BASE_URL,
        max_retries=0,
        http_client=http_client,
    )
    provider = OpenRouterProvider(openai_client=client)
    return lambda model_id: OpenRouterModel(model_id, provider=provider)


class OpenRouterAgent:
    def __init__(
        self,
        db: Database,
        ledger: SpendLedger,
        build_model: Callable[[str], Model],
        price_limit: Callable[[str], Awaitable[PriceLimit]],
    ) -> None:
        self._db = db
        self._ledger = ledger
        self._build_model = build_model
        self._price_limit = price_limit

    async def draft_profile(self, text: str, current: Profile) -> Profile:
        prompt = (
            f"Current Profile:\n{current.model_dump_json()}\n\nNew text from the engineer:\n{text}"
        )
        return await self._run("draft_profile", DRAFT_PROFILE, prompt, Profile)

    async def _run[Output](
        self, operation: str, instructions: str, prompt: str, output_type: type[Output]
    ) -> Output:
        async with self._db.begin() as conn:
            model_id = (await fetch_one(conn, "SELECT agent_model FROM settings"))["agent_model"]
        model = self._build_model(model_id)
        limit = await self._price_limit(model_id)
        settings = OpenRouterModelSettings(
            timeout=REQUEST_TIMEOUT_SECONDS,
            max_tokens=MAX_OUTPUT_TOKENS,
            openrouter_provider={
                # Prompts carry the owner's CV: only providers that don't store or train on them.
                "data_collection": "deny",
                # Per million tokens. Keeps the bill within what the ledger reserved.
                "max_price": {
                    "prompt": float(limit.prompt * 1_000_000),
                    "completion": float(limit.completion * 1_000_000),
                },
            },
        )
        agent = PydanticAgent(
            MeteredModel(model, self._ledger, operation, limit, MAX_OUTPUT_TOKENS),
            output_type=output_type,
            instructions=instructions,
            model_settings=settings,
        )
        try:
            return (await agent.run(prompt)).output
        except AgentRunError as exc:
            # Without the traceback, whose causes can quote the prompt or the answer.
            logger.error("agent operation %s failed: %s", operation, type(exc).__name__)
            raise AgentError(f"The model {model_id} failed: {exc}") from exc
