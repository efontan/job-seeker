from pydantic_ai.messages import ModelMessage, ModelResponse
from pydantic_ai.models import Model, ModelRequestParameters
from pydantic_ai.models.wrapper import WrapperModel
from pydantic_ai.settings import ModelSettings

from job_seeker.spending import SpendLedger


class MeteredModel(WrapperModel):
    """Checks the spend cap before every model request and records its cost after, so
    retries and tool-call rounds within one Agent run are all counted."""

    def __init__(self, wrapped: Model, ledger: SpendLedger, operation: str) -> None:
        super().__init__(wrapped)
        self._ledger = ledger
        self._operation = operation

    async def request(
        self,
        messages: list[ModelMessage],
        model_settings: ModelSettings | None,
        model_request_parameters: ModelRequestParameters,
    ) -> ModelResponse:
        await self._ledger.require_budget()
        response = await super().request(messages, model_settings, model_request_parameters)
        await self._ledger.record(
            operation=self._operation,
            model=self.wrapped.model_name,
            input_tokens=response.usage.input_tokens,
            output_tokens=response.usage.output_tokens,
            cost_usd=response.usage.cost,
        )
        return response

    def request_stream(self, *args, **kwargs):
        # Streaming arrives with the chat Channels; until then it must not go unmetered.
        raise NotImplementedError("streamed requests are not metered yet")
