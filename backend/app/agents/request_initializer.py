
"""Trusted request initialization for agent orchestration."""

import logging
from uuid import uuid4

from pydantic import ValidationError
from sqlalchemy.orm import Session

from app.agents.execution_state import AgentExecutionState
from app.agents.llm.deadline import ExecutionDeadline
from app.agents.llm.retry_policy import LLMCallBudget
from app.agents.tools.tool_authorization import ToolAuthorization
from app.agents.tools.tool_execution_budget import ToolExecutionBudget
from app.agents.tools.tool_execution_evidence import ToolExecutionEvidence
from app.core.config import Settings
from app.guardrails.config import DEFAULT_GUARDRAIL_CONFIG
from app.models.user import User
from app.schemas.agent_chat import ChatRequest
from app.schemas.agent_error import AgentErrorCode, AgentException
from app.services.conversation_claim import (
    ConversationClaimError,
    ConversationClaimService,
)
from app.services.conversation_service import ConversationService


logger = logging.getLogger(__name__)


class AgentRequestInitializer:
    """Prepare one authenticated, claimed agent execution."""

    def __init__(
        self,
        db: Session,
        *,
        settings: Settings,
    ) -> None:
        self.db = db
        self.settings = settings
        self.conversations = ConversationService(db)
        self.claims = ConversationClaimService(db)

    def initialize(
        self,
        *,
        authenticated_user: User,
        request: ChatRequest,
    ) -> AgentExecutionState:
        """Initialize execution without invoking tools or the LLM."""

        if type(request) is not ChatRequest:
            raise AgentException(
                AgentErrorCode.INVALID_REQUEST
            )

        try:
            request = ChatRequest.model_validate(
                request.model_dump(mode="json"),
                strict=True,
            )
        except (ValidationError, ValueError, TypeError):
            raise AgentException(
                AgentErrorCode.INVALID_REQUEST
            ) from None

        if not isinstance(authenticated_user, User):
            raise AgentException(
                AgentErrorCode.ACCESS_DENIED
            )

        if self.db.in_transaction():
            raise AgentException(
                AgentErrorCode.INTERNAL_ERROR
            )

        # Preliminary eligibility check only.
        # These temporary identifiers are never used for execution.
        try:
            user_id = authenticated_user.id

            ToolAuthorization(
                authenticated_user=authenticated_user,
                request_id=str(uuid4()),
                conversation_id=uuid4(),
                conversation_owner_id=user_id,
            )
        except AgentException:
            raise
        except Exception:
            raise AgentException(
                AgentErrorCode.ACCESS_DENIED
            ) from None

        # Reject an unexpected transaction opened by ORM access.
        if self.db.in_transaction():
            raise AgentException(
                AgentErrorCode.INTERNAL_ERROR
            )

        claim = None
        conversation_id = request.conversation_id

        try:
            deadline = ExecutionDeadline(
                self.settings.agent_deadline_seconds
            )

            llm_budget = LLMCallBudget(
                self.settings.agent_max_llm_calls
            )

            deadline.ensure_active()

            if conversation_id is None:
                conversation = (
                    self.conversations.create_conversation(
                        user_id=user_id
                    )
                )
                conversation_id = conversation.conversation_id

            deadline.ensure_active()

            # Ownership and active status are verified under lock.
            claim = self.claims.acquire(
                user_id=user_id,
                conversation_id=conversation_id,
            )

            deadline.ensure_active()

            authorization = ToolAuthorization(
                authenticated_user=authenticated_user,
                request_id=str(claim.request_id),
                conversation_id=conversation_id,
                conversation_owner_id=user_id,
            )

            tool_budget = ToolExecutionBudget(
                authorization=authorization,
                check_deadline=deadline.ensure_active,
                config=DEFAULT_GUARDRAIL_CONFIG,
            )

            evidence = ToolExecutionEvidence(
                authorization=authorization,
                max_calls=tool_budget.max_calls,
            )

            state = AgentExecutionState(
                authorization=authorization,
                claim_generation=claim.generation,
                message=request.message,
                deadline=deadline,
                llm_budget=llm_budget,
                tool_budget=tool_budget,
                evidence=evidence,
            )

            if self.db.in_transaction():
                raise AgentException(
                    AgentErrorCode.INTERNAL_ERROR
                )

            self.claims.require_current(
                user_id=user_id,
                conversation_id=conversation_id,
                request_id=claim.request_id,
                generation=claim.generation,
            )

            deadline.ensure_active()

            return state

        except Exception as error:
            # The initializer has not dispatched any banking tool
            # or started an external worker.
            if claim is not None:
                try:
                    if self.db.in_transaction():
                        self.db.rollback()

                    self.claims.release(
                        user_id=user_id,
                        conversation_id=conversation_id,
                        request_id=claim.request_id,
                        generation=claim.generation,
                        worker_stopped=True,
                        financial_state_resolved=True,
                    )
                except Exception:
                    # Preserve unresolved claims when release fails.
                    logger.error(
                        "Agent initialization claim cleanup failed."
                    )

                    raise AgentException(
                        AgentErrorCode.INTERNAL_ERROR
                    ) from None

            if isinstance(error, AgentException):
                raise

            if isinstance(error, ConversationClaimError):
                raise AgentException(
                    AgentErrorCode.INVALID_REQUEST
                ) from None

            raise AgentException(
                AgentErrorCode.INTERNAL_ERROR
            ) from None
