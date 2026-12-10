from collections.abc import Sequence

from langchain_core.messages import BaseMessage
from langchain_google_genai import ChatGoogleGenerativeAI
from pydantic import ValidationError

from app.agents.llm.factory import create_gemini_client
from app.core.config import Settings
from app.schemas.agent_error import AgentErrorCode, AgentException
from app.schemas.agent_output import AgentOutput


class GeminiClient:
    """Asynchronous Gemini client for structured agent responses."""

    def __init__(
        self,
        config: Settings | None = None,
        *,
        client: ChatGoogleGenerativeAI | None = None,
    ) -> None:
        self._client = (
            client
            if client is not None
            else create_gemini_client(config)
        )

    async def invoke_structured(
        self,
        messages: Sequence[BaseMessage],
    ) -> AgentOutput:
        """Invoke Gemini and validate its structured response."""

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

        structured_client = self._client.with_structured_output(
            AgentOutput,
            method="json_schema",
            include_raw=True,
        )

        result = await structured_client.ainvoke(
            list(messages)
        )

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
            return AgentOutput.model_validate(
                parsed.model_dump()
            )
        except ValidationError:
            raise AgentException(
                AgentErrorCode.INVALID_LLM_RESPONSE
            ) from None