import asyncio
from collections.abc import Sequence

from langchain_core.messages import BaseMessage
from langchain_google_genai import ChatGoogleGenerativeAI
from pydantic import ValidationError

from app.agents.llm.deadline import ExecutionDeadline
from app.agents.llm.factory import create_gemini_client
from app.core.config import Settings, get_settings
from app.schemas.agent_error import AgentErrorCode, AgentException
from app.schemas.agent_output import AgentOutput


class GeminiClient:
    """Asynchronous Gemini client with deadline enforcement."""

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

    async def invoke_structured(
        self,
        messages: Sequence[BaseMessage],
        *,
        deadline: ExecutionDeadline | None = None,
    ) -> AgentOutput:
        """Invoke Gemini within the available execution budget."""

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

        if not isinstance(deadline, ExecutionDeadline):
            raise AgentException(
                AgentErrorCode.INVALID_REQUEST
            )

        deadline.ensure_active()

        structured_client = self._client.with_structured_output(
            AgentOutput,
            method="json_schema",
            include_raw=True,
        )

        timeout = deadline.invocation_timeout(
            self._config.gemini_timeout_seconds
        )

        try:
            async with asyncio.timeout(timeout):
                result = await structured_client.ainvoke(
                    list(messages)
                )

        except TimeoutError:
            raise AgentException(
                AgentErrorCode.TIMEOUT
            ) from None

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