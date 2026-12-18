"""The Agent implemented with PydanticAI over OpenRouter."""

import logging
from collections.abc import Callable

from pydantic import SecretStr
from pydantic_ai import Agent as PydanticAgent
from pydantic_ai.exceptions import AgentRunError
from pydantic_ai.models import Model
from pydantic_ai.models.openrouter import OpenRouterModel
from pydantic_ai.providers.openrouter import OpenRouterProvider

from job_seeker.agent.interface import AgentError, AgentNotConfigured
from job_seeker.agent.metering import MeteredModel
from job_seeker.db import Database, fetch_one
from job_seeker.profile import Profile
from job_seeker.spending import SpendLedger

logger = logging.getLogger(__name__)

REQUEST_TIMEOUT_SECONDS = 120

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


def openrouter_models(api_key: SecretStr | None) -> Callable[[str], Model]:
    """Builds the OpenRouter model with a given id."""
    if api_key is None or not api_key.get_secret_value():

        def not_configured(_: str) -> Model:
            raise AgentNotConfigured("Set OPENROUTER_API_KEY in .env and restart to use the Agent.")

        return not_configured

    provider = OpenRouterProvider(api_key=api_key)
    return lambda model_id: OpenRouterModel(model_id, provider=provider)


class OpenRouterAgent:
    def __init__(
        self,
        db: Database,
        ledger: SpendLedger,
        build_model: Callable[[str], Model],
    ) -> None:
        self._db = db
        self._ledger = ledger
        self._build_model = build_model

    async def draft_profile(self, text: str, current: Profile) -> Profile:
        prompt = (
            f"Current Profile:\n{current.model_dump_json()}\n\nNew text from the engineer:\n{text}"
        )
        return await self._run("draft_profile", DRAFT_PROFILE, prompt, Profile)

    async def _run[Output](
        self, operation: str, instructions: str, prompt: str, output_type: type[Output]
    ) -> Output:
        async with self._db.connection() as conn:
            model_id = (await fetch_one(conn, "SELECT agent_model FROM settings"))["agent_model"]
        model = MeteredModel(self._build_model(model_id), self._ledger, operation)
        agent = PydanticAgent(
            model,
            output_type=output_type,
            instructions=instructions,
            model_settings={"timeout": REQUEST_TIMEOUT_SECONDS},
        )
        try:
            return (await agent.run(prompt)).output
        except AgentRunError as exc:
            logger.exception("agent operation %s failed", operation)
            raise AgentError(f"The model {model_id} failed: {exc}") from exc
