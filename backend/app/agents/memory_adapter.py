
"""Read-only LangChain conversation memory adapter."""

from uuid import UUID

from langchain_core.messages import BaseMessage
from sqlalchemy.orm import Session

from app.agents.execution_state import (
    AgentExecutionState,
    ExecutionStatus,
)
from app.agents.prompts.prompt_builder import (
    DEFAULT_HISTORY_LIMIT,
    PromptBudgetExceeded,
    TokenCounter,
)
from app.guardrails.config import (
    DEFAULT_GUARDRAIL_CONFIG,
    GuardrailConfig,
)
from app.schemas.agent_tool_result import AgentToolResult
from app.services.conversation_history import (
    ConversationHistoryService,
)


class LangChainMemoryAdapter:
    """Build bounded prompts using authorized conversation history.

    The caller must authenticate the customer and complete
    mandatory input auditing before invoking this adapter.

    Memory is context only, never authorization evidence.
    """

    def __init__(
        self,
        db: Session,
        *,
        count_tokens: TokenCounter,
        history_limit: int = DEFAULT_HISTORY_LIMIT,
        config: GuardrailConfig = DEFAULT_GUARDRAIL_CONFIG,
    ) -> None:
        self.history = ConversationHistoryService(
            db,
            count_tokens=count_tokens,
            history_limit=history_limit,
            config=config,
        )

        self.builder = self.history.builder

    def build_messages(
        self,
        *,
        user_id: UUID,
        conversation_id: UUID,
        request_id: UUID,
        message: str,
        tool_results: tuple[AgentToolResult, ...] = (),
    ) -> list[BaseMessage]:
        """Build messages from explicitly supplied backend context."""

        history = self.history.load_history(
            user_id=user_id,
            conversation_id=conversation_id,
            request_id=request_id,
            message=message,
        )

        # Validate the base prompt, including tool results.
        base_messages = self.builder.build_messages(
            message=message,
            conversation_id=conversation_id,
            request_id=request_id,
            tool_results=tool_results,
        )

        candidates = history

        while candidates:
            try:
                return self.builder.build_messages(
                    message=message,
                    conversation_id=conversation_id,
                    request_id=request_id,
                    history=candidates,
                    tool_results=tool_results,
                )

            except PromptBudgetExceeded:
                # Remove the oldest complete conversation turn.
                candidates = candidates[2:]

        return base_messages

    def build_for_execution(
        self,
        *,
        state: AgentExecutionState,
    ) -> list[BaseMessage]:
        """Build a prompt using only a trusted request execution state.

        This method does not start execution, call an LLM, execute tools,
        or persist conversation messages.
        """

        if type(state) is not AgentExecutionState:
            from app.schemas.agent_error import (
                AgentErrorCode,
                AgentException,
            )

            raise AgentException(AgentErrorCode.INVALID_REQUEST)

        if state.status not in (
            ExecutionStatus.INITIALIZED,
            ExecutionStatus.RUNNING,
        ):
            from app.schemas.agent_error import (
                AgentErrorCode,
                AgentException,
            )

            raise AgentException(AgentErrorCode.INTERNAL_ERROR)

        # Reject expired requests before accessing conversation history.
        state.deadline.ensure_active()

        # Read the underlying trusted context directly.
        # Validate it explicitly exactly once.
        context = state.authorization.context
        state.authorization.validate_context(context)

        messages = self.build_messages(
            user_id=context.user_id,
            conversation_id=context.conversation_id,
            request_id=context.request_id,
            message=state.message,
            tool_results=state.tool_results,
        )

        # Reject a prompt that completed after the request deadline.
        state.deadline.ensure_active()

        return messages
