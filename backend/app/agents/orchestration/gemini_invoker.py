"""Execution-state integration for structured Gemini invocation."""

from collections.abc import Sequence

from langchain_core.messages import BaseMessage

from app.agents.llm.gemini_client import GeminiClient
from app.agents.orchestration.execution_state import (
    AgentExecutionState,
    ExecutionStatus,
)
from app.schemas.agent_error import (
    AgentErrorCode,
    AgentException,
)
from app.schemas.agent_output import AgentOutput


class ExecutionLLMInvoker:
    """Invoke Gemini using the budgets owned by one execution."""

    def __init__(
        self,
        *,
        gemini_client: GeminiClient,
    ) -> None:
        if not isinstance(gemini_client, GeminiClient):
            raise AgentException(
                AgentErrorCode.INTERNAL_ERROR
            )

        self._gemini_client = gemini_client

    async def invoke(
        self,
        *,
        state: AgentExecutionState,
        messages: Sequence[BaseMessage],
    ) -> AgentOutput:
        """Generate and store a validated candidate response."""

        if type(state) is not AgentExecutionState:
            raise AgentException(
                AgentErrorCode.INTERNAL_ERROR
            )

        if state.status is not ExecutionStatus.RUNNING:
            raise AgentException(
                AgentErrorCode.INTERNAL_ERROR
            )

        # Validate the trusted request context and deadline.
        state.context
        state.deadline.ensure_active()

        # Reuse the request-owned deadline and call budget.
        output = await self._gemini_client.invoke_structured(
            messages,
            deadline=state.deadline,
            budget=state.llm_budget,
        )

        # Revalidate after the asynchronous provider call.
        state.context
        state.deadline.ensure_active()

        if state.status is not ExecutionStatus.RUNNING:
            raise AgentException(
                AgentErrorCode.INTERNAL_ERROR
            )

        if type(output) is not AgentOutput:
            raise AgentException(
                AgentErrorCode.INVALID_LLM_RESPONSE
            )

        # Store only through the execution state's validator.
        state.set_candidate_output(output)

        return state.candidate_output