import asyncio
from dataclasses import FrozenInstanceError, replace
from threading import Event, Thread
from unittest.mock import Mock
from uuid import uuid4

import pytest

from app.agents.tools.tool_authorization import ToolAuthorization
from app.agents.tools.tool_execution_budget import (
    ToolAttempt, ToolBudgetSnapshot, ToolExecutionBudget,
)
from app.guardrails.config import DEFAULT_GUARDRAIL_CONFIG
from app.models import User, UserRole
from app.schemas.agent_error import AgentErrorCode, AgentException

pytestmark = pytest.mark.unit


@pytest.fixture
def authority():
    customer = User(
        id=uuid4(), full_name="Test Customer", email="tool-budget@example.com",
        password_hash="test-only-hash", role=UserRole.CUSTOMER.value,
        is_active=True,
    )
    return ToolAuthorization(
        authenticated_user=customer,
        request_id=str(uuid4()),
        conversation_id=uuid4(),
        conversation_owner_id=customer.id,
    )


@pytest.fixture
def deadline_check():
    return Mock(return_value=None)


@pytest.fixture
def budget(authority, deadline_check):
    return ToolExecutionBudget(
        authorization=authority, check_deadline=deadline_check,
    )


def assert_code(exc, code):
    assert exc.value.code == code.value


def test_default_limit_and_initial_snapshot(budget):
    assert budget.max_calls == DEFAULT_GUARDRAIL_CONFIG.max_tool_calls == 5
    assert budget.snapshot() == ToolBudgetSnapshot(0, 5, False)
    assert budget.used_calls == 0
    assert budget.remaining_calls == 5


def test_exact_pre_reservation_count(budget, authority, deadline_check):
    for previous in range(budget.max_calls):
        with budget.attempt(context=authority.context) as attempt:
            assert type(attempt) is ToolAttempt
            assert attempt.completed_calls == previous
            assert attempt.attempt_number == previous + 1
            assert budget.used_calls == previous + 1
            assert budget.remaining_calls == budget.max_calls - previous - 1
            assert budget.snapshot().active is True
        assert budget.snapshot().active is False
    assert deadline_check.call_count == budget.max_calls


def test_limit_exhaustion_is_saturated(budget, authority):
    for _ in range(budget.max_calls):
        with budget.attempt(context=authority.context):
            pass
    for _ in range(3):
        with pytest.raises(AgentException) as exc:
            with budget.attempt(context=authority.context):
                pytest.fail("Exhausted budget admitted a proposal.")
        assert_code(exc, AgentErrorCode.RATE_LIMIT_EXCEEDED)
        assert budget.snapshot() == ToolBudgetSnapshot(5, 5, False)


@pytest.mark.parametrize("error", [
    AgentException(AgentErrorCode.ACCESS_DENIED),
    AgentException(AgentErrorCode.INVALID_LLM_RESPONSE),
    AgentException(AgentErrorCode.GUARDRAIL_UNAVAILABLE),
    ValueError("invalid"),
    RuntimeError("service failure"),
    KeyboardInterrupt(),
    asyncio.CancelledError(),
])
def test_failed_admitted_attempt_not_refunded(budget, authority, error):
    with pytest.raises(type(error)) as exc:
        with budget.attempt(context=authority.context):
            raise error
    assert exc.value is error
    assert budget.snapshot() == ToolBudgetSnapshot(1, 5, False)
    with budget.attempt(context=authority.context) as attempt:
        assert attempt.completed_calls == 1


def test_attempt_metadata_immutable(budget, authority):
    with budget.attempt(context=authority.context) as attempt:
        with pytest.raises(FrozenInstanceError):
            attempt.completed_calls = 100
    snapshot = budget.snapshot()
    with pytest.raises(FrozenInstanceError):
        snapshot.used_calls = 0
    assert budget.used_calls == 1


@pytest.mark.parametrize("field", ["max_calls", "used_calls", "remaining_calls"])
def test_public_counters_read_only(budget, field):
    with pytest.raises(AttributeError):
        setattr(budget, field, 0)


def test_reentrant_call_rejected(budget, authority, deadline_check):
    with budget.attempt(context=authority.context):
        with pytest.raises(AgentException) as exc:
            with budget.attempt(context=authority.context):
                pytest.fail("Nested call was admitted.")
        assert_code(exc, AgentErrorCode.CONVERSATION_BUSY)
        assert budget.snapshot() == ToolBudgetSnapshot(1, 5, True)
        assert deadline_check.call_count == 1
    assert budget.snapshot() == ToolBudgetSnapshot(1, 5, False)


def test_thread_overlap_rejected(budget, authority):
    entered = Event()
    release = Event()
    outcomes = []

    def worker():
        try:
            with budget.attempt(context=authority.context):
                entered.set()
                if not release.wait(timeout=5):
                    raise RuntimeError("Test release signal timed out.")
        except BaseException as error:
            outcomes.append(error)

    thread = Thread(target=worker, daemon=True)
    thread.start()
    try:
        assert entered.wait(timeout=5)
        with pytest.raises(AgentException) as exc:
            with budget.attempt(context=authority.context):
                pytest.fail("Overlapping thread admitted.")
        assert_code(exc, AgentErrorCode.CONVERSATION_BUSY)
        assert budget.snapshot() == ToolBudgetSnapshot(1, 5, True)
    finally:
        release.set()
        thread.join(timeout=5)

    assert not thread.is_alive()
    assert outcomes == []
    with budget.attempt(context=authority.context) as attempt:
        assert attempt.completed_calls == 1


def test_async_overlap_rejected(budget, authority):
    async def scenario():
        entered = asyncio.Event()
        release = asyncio.Event()

        async def first():
            with budget.attempt(context=authority.context):
                entered.set()
                await release.wait()

        task = asyncio.create_task(first())
        try:
            await asyncio.wait_for(entered.wait(), timeout=5)
            with pytest.raises(AgentException) as exc:
                with budget.attempt(context=authority.context):
                    pytest.fail("Overlapping async call admitted.")
            assert_code(exc, AgentErrorCode.CONVERSATION_BUSY)
            assert budget.used_calls == 1
        finally:
            release.set()
            await asyncio.wait_for(task, timeout=5)

    asyncio.run(scenario())
    assert budget.snapshot().active is False


def test_async_cancellation_releases_gate(budget, authority):
    async def scenario():
        entered = asyncio.Event()

        async def operation():
            with budget.attempt(context=authority.context):
                entered.set()
                await asyncio.Event().wait()

        task = asyncio.create_task(operation())
        await asyncio.wait_for(entered.wait(), timeout=5)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(scenario())
    assert budget.snapshot() == ToolBudgetSnapshot(1, 5, False)
    with budget.attempt(context=authority.context) as attempt:
        assert attempt.completed_calls == 1


@pytest.mark.parametrize("value", [None, {}, "context", True])
def test_invalid_context_not_admitted(budget, deadline_check, value):
    with pytest.raises(AgentException) as exc:
        with budget.attempt(context=value):
            pytest.fail("Invalid context admitted.")
    assert_code(exc, AgentErrorCode.ACCESS_DENIED)
    assert budget.snapshot() == ToolBudgetSnapshot(0, 5, False)
    deadline_check.assert_not_called()


def test_value_equal_context_copy_rejected(budget, authority):
    with pytest.raises(AgentException) as exc:
        with budget.attempt(context=replace(authority.context)):
            pytest.fail("Unbound copy admitted.")
    assert_code(exc, AgentErrorCode.ACCESS_DENIED)
    assert budget.used_calls == 0


@pytest.mark.parametrize("field", ["user_id", "request_id", "conversation_id"])
def test_foreign_context_rejected(budget, authority, field):
    foreign = replace(authority.context, **{field: uuid4()})
    with pytest.raises(AgentException) as exc:
        with budget.attempt(context=foreign):
            pytest.fail("Foreign context admitted.")
    assert_code(exc, AgentErrorCode.ACCESS_DENIED)
    assert budget.used_calls == 0


def test_expired_deadline_prevents_reservation(budget, authority, deadline_check):
    deadline_check.side_effect = AgentException(AgentErrorCode.TIMEOUT)
    with pytest.raises(AgentException) as exc:
        with budget.attempt(context=authority.context):
            pytest.fail("Expired request admitted.")
    assert_code(exc, AgentErrorCode.TIMEOUT)
    assert budget.snapshot() == ToolBudgetSnapshot(0, 5, False)


def test_deadline_rechecked_before_dispatch(budget, authority, deadline_check):
    with pytest.raises(AgentException) as exc:
        with budget.attempt(context=authority.context):
            deadline_check.side_effect = AgentException(AgentErrorCode.TIMEOUT)
            budget.ensure_deadline()
            pytest.fail("Expired request reached dispatch.")
    assert_code(exc, AgentErrorCode.TIMEOUT)
    assert budget.snapshot() == ToolBudgetSnapshot(1, 5, False)


@pytest.mark.parametrize("value", [True, False, 0, "ok"])
def test_invalid_deadline_return_fails_closed(
    budget, authority, deadline_check, value,
):
    deadline_check.return_value = value
    with pytest.raises(AgentException) as exc:
        with budget.attempt(context=authority.context):
            pytest.fail("Invalid deadline result admitted.")
    assert_code(exc, AgentErrorCode.INTERNAL_ERROR)
    assert budget.snapshot() == ToolBudgetSnapshot(0, 5, False)


def test_deadline_error_sanitized(budget, authority, deadline_check):
    deadline_check.side_effect = RuntimeError("PRIVATE_CLOCK_FAILURE")
    with pytest.raises(AgentException) as exc:
        with budget.attempt(context=authority.context):
            pytest.fail("Failed deadline check admitted.")
    assert_code(exc, AgentErrorCode.INTERNAL_ERROR)
    assert "PRIVATE_CLOCK_FAILURE" not in str(exc.value)
    assert budget.snapshot() == ToolBudgetSnapshot(0, 5, False)


@pytest.mark.parametrize("value", [None, {}, "authority", True])
def test_invalid_authorization_rejected(deadline_check, value):
    with pytest.raises(AgentException) as exc:
        ToolExecutionBudget(authorization=value, check_deadline=deadline_check)
    assert_code(exc, AgentErrorCode.ACCESS_DENIED)


@pytest.mark.parametrize("value", [None, {}, "deadline", True])
def test_non_callable_deadline_rejected(authority, value):
    with pytest.raises(AgentException) as exc:
        ToolExecutionBudget(authorization=authority, check_deadline=value)
    assert_code(exc, AgentErrorCode.INTERNAL_ERROR)


@pytest.mark.parametrize("value", [None, {}, "config", True])
def test_invalid_guardrail_config_rejected(authority, deadline_check, value):
    with pytest.raises(AgentException) as exc:
        ToolExecutionBudget(
            authorization=authority, check_deadline=deadline_check, config=value,
        )
    assert_code(exc, AgentErrorCode.INTERNAL_ERROR)


def test_independent_requests_have_independent_budgets(
    budget, authority, deadline_check,
):
    customer = User(
        id=authority.context.user_id, full_name="Test Customer",
        email="tool-budget@example.com", password_hash="test-only-hash",
        role=UserRole.CUSTOMER.value, is_active=True,
    )
    other = ToolAuthorization(
        authenticated_user=customer,
        request_id=str(uuid4()),
        conversation_id=authority.context.conversation_id,
        conversation_owner_id=customer.id,
    )
    other_budget = ToolExecutionBudget(
        authorization=other, check_deadline=deadline_check,
    )
    with budget.attempt(context=authority.context):
        with other_budget.attempt(context=other.context):
            assert budget.used_calls == other_budget.used_calls == 1
    assert budget.snapshot().active is other_budget.snapshot().active is False


def test_no_banking_services_invoked_by_budget(budget, authority):
    # The scope yields reservation metadata, never handlers or service objects.
    with budget.attempt(context=authority.context) as attempt:
        assert type(attempt) is ToolAttempt
        assert not hasattr(attempt, "handler")
        assert not hasattr(attempt, "service")


def test_custom_guardrail_limit(authority, deadline_check):
    from app.guardrails.config import GuardrailConfig

    config = GuardrailConfig(max_tool_calls=2)
    budget = ToolExecutionBudget(
        authorization=authority, check_deadline=deadline_check, config=config,
    )
    for expected in range(2):
        with budget.attempt(context=authority.context) as attempt:
            assert attempt.completed_calls == expected
    with pytest.raises(AgentException) as exc:
        with budget.attempt(context=authority.context):
            pytest.fail("Custom limit exceeded.")
    assert_code(exc, AgentErrorCode.RATE_LIMIT_EXCEEDED)
    assert budget.snapshot() == ToolBudgetSnapshot(2, 2, False)


def test_guardrail_limit_contract_and_rejected_proposals(budget, authority):
    # Pure evaluation is used only to verify the existing guardrail contract.
    # Production execution will require audited evaluation (Step 9.7.6).
    from app.schemas.guardrail import GuardrailDecision, GuardrailReasonCode
    from app.services.guardrail_service import GuardrailService

    service = GuardrailService(config=DEFAULT_GUARDRAIL_CONFIG)
    with budget.attempt(context=authority.context) as attempt:
        result, arguments = service.evaluate_tool(
            "execute_transfer", "{}", completed_calls=attempt.completed_calls,
        )
        assert result.decision == GuardrailDecision.BLOCK
        assert arguments is None

    with budget.attempt(context=authority.context) as attempt:
        result, arguments = service.evaluate_tool(
            "get_accounts", '{"user_id":"not-authorized"}',
            completed_calls=attempt.completed_calls,
        )
        assert result.decision == GuardrailDecision.BLOCK
        assert arguments is None

    while budget.remaining_calls:
        with budget.attempt(context=authority.context) as attempt:
            result, arguments = service.evaluate_tool(
                "get_accounts", "{}", completed_calls=attempt.completed_calls,
            )
            assert result.is_allowed
            assert arguments is not None

    # The fifth attempt used completed_calls=4; the sixth is not admitted.
    with pytest.raises(AgentException) as exc:
        with budget.attempt(context=authority.context):
            pytest.fail("Exceeded limit admitted.")
    assert_code(exc, AgentErrorCode.RATE_LIMIT_EXCEEDED)
    result, arguments = service.evaluate_tool(
        "get_accounts", "{}", completed_calls=budget.used_calls,
    )
    assert result.decision == GuardrailDecision.BLOCK
    assert arguments is None
    assert result.checks[-1].reason_code == GuardrailReasonCode.TOOL_CALL_LIMIT_EXCEEDED
