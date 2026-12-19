import json

from pydantic_ai.exceptions import ModelHTTPError
from pydantic_ai.messages import ModelMessage, ModelMessagesTypeAdapter, ModelResponse
from pydantic_ai.models import Model, ModelRequestParameters
from pydantic_ai.models.wrapper import WrapperModel
from pydantic_ai.settings import ModelSettings

from job_seeker.agent.prices import PriceLimit
from job_seeker.spending import SpendLedger

# Refused before any model ran, so nothing was billed. Other failures (timeouts, server
# errors) may have been, and keep their reservation.
NOT_BILLED = {400, 401, 402, 403, 404, 413, 422, 429}
# For what providers add around the messages, such as chat templates.
OVERHEAD_TOKENS = 4000


def _max_input_tokens(messages: list[ModelMessage], parameters: ModelRequestParameters) -> int:
    """No tokenizer makes more tokens than the text has bytes."""
    tools = [
        (tool.name, tool.description, tool.parameters_json_schema)
        for tool in [*parameters.function_tools, *parameters.output_tools]
    ]
    size = len(ModelMessagesTypeAdapter.dump_json(messages)) + len(json.dumps(tools))
    return size + OVERHEAD_TOKENS


class MeteredModel(WrapperModel):
    """Reserves the most each model request can cost before making it and settles the real
    cost after, so retries and tool-call rounds within one Agent run are all counted."""

    def __init__(
        self,
        wrapped: Model,
        ledger: SpendLedger,
        operation: str,
        price_limit: PriceLimit,
        max_output_tokens: int,
        job_id: int | None = None,
    ) -> None:
        super().__init__(wrapped)
        self._ledger = ledger
        self._operation = operation
        self._price_limit = price_limit
        self._max_output_tokens = max_output_tokens
        self._job_id = job_id

    async def request(
        self,
        messages: list[ModelMessage],
        model_settings: ModelSettings | None,
        model_request_parameters: ModelRequestParameters,
    ) -> ModelResponse:
        call_id = await self._ledger.reserve(
            operation=self._operation,
            model=self.wrapped.model_name,
            max_cost_usd=self._price_limit.max_cost(
                _max_input_tokens(messages, model_request_parameters), self._max_output_tokens
            ),
            job_id=self._job_id,
        )
        try:
            response = await super().request(messages, model_settings, model_request_parameters)
        except ModelHTTPError as exc:
            if exc.status_code in NOT_BILLED:
                await self._ledger.release(call_id)
            raise
        await self._ledger.settle(
            call_id,
            input_tokens=response.usage.input_tokens,
            output_tokens=response.usage.output_tokens,
            cost_usd=response.usage.cost,
            cached_tokens=response.usage.cache_read_tokens,
            reasoning_tokens=response.usage.output_reasoning_tokens,
        )
        return response

    def request_stream(self, *args, **kwargs):
        # Streaming arrives with the chat Channels; until then it must not go unmetered.
        raise NotImplementedError("streamed requests are not metered yet")
