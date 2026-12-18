"""What OpenRouter charges for a model, to know the most a call can cost before making it."""

import time
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

import httpx

from job_seeker.agent.interface import AgentError

CATALOG_URL = "https://openrouter.ai/api/v1/models?output_modalities=all"
CATALOG_TTL_SECONDS = 3600

# OpenRouter routes each call to one of many providers, some dearer than the catalog price.
# Calls accept up to this many times that price, and reserve their spend accordingly.
PRICE_MARGIN = 4


@dataclass(frozen=True)
class PriceLimit:
    """The most a call may pay, in USD per token, plus a fee some models charge per call."""

    prompt: Decimal
    completion: Decimal
    request: Decimal = Decimal(0)

    def max_cost(self, input_tokens: int, output_tokens: int) -> Decimal:
        return self.request + input_tokens * self.prompt + output_tokens * self.completion


class OpenRouterPrices:
    """Reads OpenRouter's public catalog, at most once an hour."""

    def __init__(self, client_factory=lambda: httpx.AsyncClient(timeout=20)) -> None:
        self._client_factory = client_factory
        self._catalog: dict[str, dict[str, str]] = {}
        self._read_at: float | None = None

    async def __call__(self, model_id: str) -> PriceLimit:
        """The price limit for a model. Raises AgentError when it has no known fixed price:
        without one the spend cap could not be guaranteed."""
        if self._read_at is None or time.monotonic() - self._read_at > CATALOG_TTL_SECONDS:
            await self._read_catalog()
        pricing = self._catalog.get(model_id)
        if pricing is None:
            raise AgentError(f"OpenRouter has no model {model_id}. Choose another in Settings.")
        try:
            prompt, completion = Decimal(pricing["prompt"]), Decimal(pricing["completion"])
            request = Decimal(pricing.get("request") or 0)
        except (KeyError, TypeError, InvalidOperation) as exc:
            raise AgentError(f"The price of {model_id} is unknown.") from exc
        if not (prompt >= 0 and completion >= 0 and request >= 0):  # routers report -1
            raise AgentError(
                f"{model_id} has no fixed price, so the spend cap can't cover it. "
                "Choose another model in Settings."
            )
        return PriceLimit(prompt * PRICE_MARGIN, completion * PRICE_MARGIN, request * PRICE_MARGIN)

    async def _read_catalog(self) -> None:
        try:
            async with self._client_factory() as client:
                response = await client.get(CATALOG_URL)
                response.raise_for_status()
                self._catalog = {
                    model["id"]: model.get("pricing") or {} for model in response.json()["data"]
                }
        except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
            raise AgentError("Could not read model prices from OpenRouter. Try again.") from exc
        self._read_at = time.monotonic()
