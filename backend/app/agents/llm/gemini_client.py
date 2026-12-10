import asyncio
from collections.abc import Sequence

from langchain_core.messages import BaseMessage
from langchain_google_genai import ChatGoogleGenerativeAI
from pydantic import ValidationError

from app.agents.llm.deadline import ExecutionDeadline
from app.agents.llm.error_mapper import (
    is_retryable_provider_error,
    map_provider_error,
)
from app.agents.llm.factory import create_gemini_client
from app.agents.llm.retry_policy import (
    LLMCallBudget,
    RetryPolicy,
)
from app.core.config import Settings, get_settings
from app.schemas.agent_error import (
    AgentErrorCode,
    AgentException,
)
from app.schemas.agent_output import AgentOutput


class GeminiClient:
    """Asynchronous Gemini client with controlled execution."""

    def __init__(
        self,
        config: Settings | None = None,
        *,
        client: ChatGoogleGenerativeAI | None = None,
    ) -> None:
        self._config = (
            config if config is not None else get_settings()
        )

        self._client = (
            client
            if client is not None
            else create_gemini_client(config)
        )

    def create_deadline(self) -> ExecutionDeadline:
        """Create a deadline for a new agent execution."""

        return ExecutionDeadline(
            self._config.agent_deadline_seconds
        )

    def create_call_budget(self) -> LLMCallBudget:
        """Create a call budget for a new agent execution."""

        return LLMCallBudget(
            max_calls=self._config.agent_max_llm_calls
        )

    async def invoke_structured(
        self,
        messages: Sequence[BaseMessage],
        *,
        deadline: ExecutionDeadline | None = None,
        budget: LLMCallBudget | None = None,
    ) -> AgentOutput:
        """Invoke Gemini with validation, retries and deadlines."""

        if not isinstance(messages, (list, tuple)):
            raise AgentException(
                AgentErrorCode.INVALID_REQUEST
            )

        if not messages or not all(
            isinstance(message, BaseMessage)
            for message in messages
        ):
            raise AgentException(
                AgentErrorCode.INVALID_REQUEST
            )

        if deadline is None:
            deadline = self.create_deadline()

        if budget is None:
            budget = self.create_call_budget()

        if not isinstance(deadline, ExecutionDeadline):
            raise AgentException(
                AgentErrorCode.INVALID_REQUEST
            )

        if not isinstance(budget, LLMCallBudget):
            raise AgentException(
                AgentErrorCode.INVALID_REQUEST
            )

        deadline.ensure_active()

        if budget.remaining_calls <= 0:
            raise AgentException(
                AgentErrorCode.RATE_LIMIT_EXCEEDED
            )

        try:
            structured_client = (
                self._client.with_structured_output(
                    AgentOutput,
                    method="json_schema",
                    include_raw=True,
                )
            )

            retry_policy = RetryPolicy(
                max_retries=self._config.gemini_max_retries
            )

            async def invoke_once():
                timeout = deadline.invocation_timeout(
                    self._config.gemini_timeout_seconds
                )

                try:
                    async with asyncio.timeout(timeout):
                        return await structured_client.ainvoke(
                            list(messages)
                        )

                except TimeoutError:
                    raise AgentException(
                        AgentErrorCode.TIMEOUT
                    ) from None

            result = await retry_policy.execute(
                invoke_once,
                deadline=deadline,
                budget=budget,
                is_retryable=is_retryable_provider_error,
            )

        except AgentException:
            raise

        except Exception as error:
            raise map_provider_error(error) from None

        deadline.ensure_active()

        if not isinstance(result, dict):
            raise AgentException(
                AgentErrorCode.INVALID_LLM_RESPONSE
            )

        if (
            "parsing_error" not in result
            or result["parsing_error"] is not None
        ):
            raise AgentException(
                AgentErrorCode.INVALID_LLM_RESPONSE
            )

        parsed = result.get("parsed")

        if not isinstance(parsed, AgentOutput):
            raise AgentException(
                AgentErrorCode.INVALID_LLM_RESPONSE
            )

        try:
            validated = AgentOutput.model_validate(
                parsed.model_dump()
            )

        except ValidationError:
            raise AgentException(
                AgentErrorCode.INVALID_LLM_RESPONSE
            ) from None

        deadline.ensure_active()

        return validated