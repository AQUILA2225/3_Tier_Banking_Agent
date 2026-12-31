"""Unit tests for trusted agent request initialization."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import Mock, patch
from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

from app.agents.execution_state import ExecutionStatus
from app.agents.request_initializer import AgentRequestInitializer
from app.models.user import User
from app.schemas.agent_chat import ChatRequest
from app.schemas.agent_error import AgentErrorCode, AgentException
from app.services.conversation_claim import (
    ConversationClaim,
    ConversationClaimError,
)


MODULE = "app.agents.request_initializer"
CLOCK = "app.agents.llm.deadline.monotonic"


@pytest.fixture
def db():
    session = Mock(spec=Session)
    session.in_transaction.return_value = False
    return session


@pytest.fixture
def settings():
    return SimpleNamespace(
        agent_deadline_seconds=90,
        agent_max_llm_calls=6,
    )


@pytest.fixture
def customer():
    return User(
        id=uuid4(),
        full_name="Test Customer",
        email="initializer@example.com",
        password_hash="test-password-hash",
        role="CUSTOMER",
        is_active=True,
    )


@pytest.fixture
def conversation_id():
    return uuid4()


@pytest.fixture
def claim():
    return ConversationClaim(
        request_id=uuid4(),
        generation=1,
        expires_at=datetime.now(timezone.utc)
        + timedelta(seconds=300),
    )


@pytest.fixture
def initializer(db, settings, conversation_id, claim):
    with (
        patch(f"{MODULE}.ConversationService") as conversations,
        patch(f"{MODULE}.ConversationClaimService") as claims,
    ):
        service = AgentRequestInitializer(
            db,
            settings=settings,
        )

        conversations.return_value.create_conversation.return_value = (
            SimpleNamespace(conversation_id=conversation_id)
        )

        claims.return_value.acquire.return_value = claim

        yield service


def test_initialize_existing_conversation(
    initializer, customer, conversation_id, claim
):
    state = initializer.initialize(
        authenticated_user=customer,
        request=ChatRequest(
            conversation_id=str(conversation_id),
            message="Show my accounts",
        ),
    )

    assert state.context.user_id == customer.id
    assert state.context.conversation_id == conversation_id
    assert state.context.request_id == claim.request_id
    assert state.claim_generation == claim.generation
    assert state.message == "Show my accounts"
    assert state.status is ExecutionStatus.INITIALIZED

    initializer.conversations.create_conversation.assert_not_called()

    initializer.claims.acquire.assert_called_once_with(
        user_id=customer.id,
        conversation_id=conversation_id,
    )


def test_initialize_new_conversation(
    initializer, customer, conversation_id
):
    state = initializer.initialize(
        authenticated_user=customer,
        request=ChatRequest(message="Show my accounts"),
    )

    initializer.conversations.create_conversation.assert_called_once_with(
        user_id=customer.id
    )

    assert state.context.conversation_id == conversation_id


def test_initial_budgets(
    initializer, customer
):
    state = initializer.initialize(
        authenticated_user=customer,
        request=ChatRequest(message="Show my accounts"),
    )

    assert state.deadline.timeout_seconds == 90
    assert state.llm_budget.used_calls == 0
    assert state.llm_budget.remaining_calls == 6
    assert state.tool_budget.used_calls == 0
    assert state.tool_budget.max_calls == 5
    assert state.tool_budget.remaining_calls == 5
    assert state.tool_budget.snapshot().active is False


def test_initial_evidence(
    initializer, customer, claim
):
    state = initializer.initialize(
        authenticated_user=customer,
        request=ChatRequest(message="Show my accounts"),
    )

    evidence = state.evidence_snapshot()

    assert evidence.request_id == claim.request_id
    assert evidence.records == ()
    assert evidence.omitted_attempts == 0


def test_initial_state_has_no_results(
    initializer, customer
):
    state = initializer.initialize(
        authenticated_user=customer,
        request=ChatRequest(message="Show my accounts"),
    )

    assert state.tool_results == ()
    assert state.candidate_output is None
    assert state.reconciliation_required is False


def test_current_claim_verified(
    initializer, customer, conversation_id, claim
):
    initializer.initialize(
        authenticated_user=customer,
        request=ChatRequest(
            conversation_id=str(conversation_id),
            message="Show my accounts",
        ),
    )

    initializer.claims.require_current.assert_called_once_with(
        user_id=customer.id,
        conversation_id=conversation_id,
        request_id=claim.request_id,
        generation=claim.generation,
    )

    initializer.claims.release.assert_not_called()


@pytest.mark.parametrize(
    "invalid_request",
    [
        None,
        {},
        "Show my accounts",
        object(),
    ],
)
def test_invalid_request_type(
    initializer, customer, invalid_request
):
    with pytest.raises(AgentException) as error:
        initializer.initialize(
            authenticated_user=customer,
            request=invalid_request,
        )

    assert error.value.code == AgentErrorCode.INVALID_REQUEST.value

    initializer.claims.acquire.assert_not_called()
    initializer.conversations.create_conversation.assert_not_called()


@pytest.mark.parametrize(
    "message",
    [
        "",
        "   ",
        "a" * 2001,
        "Invalid\x00message",
    ],
)
def test_invalid_constructed_request(
    initializer, customer, message
):
    request = ChatRequest.model_construct(
        message=message,
        conversation_id=None,
    )

    with pytest.raises(AgentException) as error:
        initializer.initialize(
            authenticated_user=customer,
            request=request,
        )

    assert error.value.code == AgentErrorCode.INVALID_REQUEST.value
    initializer.claims.acquire.assert_not_called()


def test_invalid_authenticated_user(initializer):
    with pytest.raises(AgentException) as error:
        initializer.initialize(
            authenticated_user=None,
            request=ChatRequest(message="Show my accounts"),
        )

    assert error.value.code == AgentErrorCode.ACCESS_DENIED.value
    initializer.claims.acquire.assert_not_called()


def test_inactive_customer(initializer, customer):
    customer.is_active = False

    with pytest.raises(AgentException) as error:
        initializer.initialize(
            authenticated_user=customer,
            request=ChatRequest(message="Show my accounts"),
        )

    assert error.value.code == AgentErrorCode.ACCESS_DENIED.value

    initializer.conversations.create_conversation.assert_not_called()
    initializer.claims.acquire.assert_not_called()


def test_non_customer_role(initializer, customer):
    customer.role = "ADMIN"

    with pytest.raises(AgentException):
        initializer.initialize(
            authenticated_user=customer,
            request=ChatRequest(message="Show my accounts"),
        )

    initializer.claims.acquire.assert_not_called()


def test_existing_database_transaction(
    initializer, customer, db
):
    db.in_transaction.return_value = True

    with pytest.raises(AgentException) as error:
        initializer.initialize(
            authenticated_user=customer,
            request=ChatRequest(message="Show my accounts"),
        )

    assert error.value.code == AgentErrorCode.INTERNAL_ERROR.value
    initializer.claims.acquire.assert_not_called()
    db.rollback.assert_not_called()


@pytest.mark.parametrize(
    "reason",
    [
        "Foreign conversation.",
        "Closed conversation.",
        "Unresolved request.",
        "Expired unresolved claim.",
    ],
)
def test_claim_rejection(
    initializer, customer, conversation_id, reason
):
    initializer.claims.acquire.side_effect = (
        ConversationClaimError(reason)
    )

    with pytest.raises(AgentException) as error:
        initializer.initialize(
            authenticated_user=customer,
            request=ChatRequest(
                conversation_id=str(conversation_id),
                message="Show my accounts",
            ),
        )

    assert error.value.code == AgentErrorCode.INVALID_REQUEST.value
    initializer.claims.release.assert_not_called()


def test_conversation_creation_failure(
    initializer, customer
):
    initializer.conversations.create_conversation.side_effect = (
        RuntimeError("Database failure")
    )

    with pytest.raises(AgentException) as error:
        initializer.initialize(
            authenticated_user=customer,
            request=ChatRequest(message="Show my accounts"),
        )

    assert error.value.code == AgentErrorCode.INTERNAL_ERROR.value

    initializer.claims.acquire.assert_not_called()
    initializer.claims.release.assert_not_called()


def test_initialization_failure_releases_claim(
    initializer, customer, conversation_id, claim
):
    with patch(
        f"{MODULE}.SecureToolExecutor",
        side_effect=RuntimeError("Initialization failure"),
    ):
        with pytest.raises(AgentException):
            initializer.initialize(
                authenticated_user=customer,
                request=ChatRequest(
                    conversation_id=str(conversation_id),
                    message="Show my accounts",
                ),
            )

    initializer.claims.release.assert_called_once_with(
        user_id=customer.id,
        conversation_id=conversation_id,
        request_id=claim.request_id,
        generation=claim.generation,
        worker_stopped=True,
        financial_state_resolved=True,
    )


def test_current_claim_failure_releases_claim(
    initializer, customer
):
    initializer.claims.require_current.side_effect = (
        ConversationClaimError("Claim expired.")
    )

    with pytest.raises(AgentException):
        initializer.initialize(
            authenticated_user=customer,
            request=ChatRequest(message="Show my accounts"),
        )

    initializer.claims.release.assert_called_once()


def test_release_failure_is_safe(
    initializer, customer, caplog
):
    initializer.claims.release.side_effect = RuntimeError(
        "synthetic-sensitive-error"
    )

    with patch(
        f"{MODULE}.SecureToolExecutor",
        side_effect=RuntimeError("Initialization failure"),
    ):
        with pytest.raises(AgentException) as error:
            initializer.initialize(
                authenticated_user=customer,
                request=ChatRequest(message="Show my accounts"),
            )

    assert error.value.code == AgentErrorCode.INTERNAL_ERROR.value
    assert "synthetic-sensitive-error" not in caplog.text
    assert "claim cleanup failed" in caplog.text


def test_shared_deadline_enforced(
    initializer, customer
):
    with patch(CLOCK, return_value=100.0) as clock:
        state = initializer.initialize(
            authenticated_user=customer,
            request=ChatRequest(message="Show my accounts"),
        )

        clock.return_value = 190.0

        with pytest.raises(AgentException) as error:
            state.tool_budget.ensure_deadline()

        assert error.value.code == AgentErrorCode.TIMEOUT.value


def test_deadline_expiration_before_claim(
    initializer, customer
):
    with patch(CLOCK, side_effect=[100.0, 190.0]):
        with pytest.raises(AgentException) as error:
            initializer.initialize(
                authenticated_user=customer,
                request=ChatRequest(message="Show my accounts"),
            )

    assert error.value.code == AgentErrorCode.TIMEOUT.value
    initializer.claims.acquire.assert_not_called()


def test_deadline_expiration_after_claim(
    initializer, customer, claim
):
    with patch(CLOCK, return_value=100.0) as clock:

        def acquire(**kwargs):
            clock.return_value = 190.0
            return claim

        initializer.claims.acquire.side_effect = acquire

        with pytest.raises(AgentException) as error:
            initializer.initialize(
                authenticated_user=customer,
                request=ChatRequest(message="Show my accounts"),
            )

    assert error.value.code == AgentErrorCode.TIMEOUT.value
    initializer.claims.release.assert_called_once()


def test_independent_execution_objects(
    initializer, customer, claim
):
    first = initializer.initialize(
        authenticated_user=customer,
        request=ChatRequest(message="Show my accounts"),
    )

    initializer.claims.acquire.return_value = ConversationClaim(
        request_id=uuid4(),
        generation=claim.generation + 1,
        expires_at=claim.expires_at,
    )

    second = initializer.initialize(
        authenticated_user=customer,
        request=ChatRequest(message="Show my balance"),
    )

    assert first.context.request_id != second.context.request_id
    assert first.deadline is not second.deadline
    assert first.llm_budget is not second.llm_budget
    assert first.tool_budget is not second.tool_budget
    assert first.evidence is not second.evidence
    assert first.tool_executor is not second.tool_executor

    first.llm_budget.consume()

    assert first.llm_budget.used_calls == 1
    assert second.llm_budget.used_calls == 0


def test_executor_owns_request_resources(initializer, customer):
    state = initializer.initialize(
        authenticated_user=customer,
        request=ChatRequest(message="Show my accounts"),
    )
    assert state.tool_executor.context is state.context
    assert state.tool_executor.execution_budget is state.tool_budget
    assert state.tool_executor.execution_evidence is state.evidence
    assert state.tool_executor.owns_execution_resources(
        authorization=state.authorization,
        tool_budget=state.tool_budget,
        evidence=state.evidence,
    )
    assert not state.tool_executor.execution_pending
