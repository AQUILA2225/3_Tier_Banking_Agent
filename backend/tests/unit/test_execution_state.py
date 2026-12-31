from dataclasses import FrozenInstanceError, replace
from uuid import uuid4

import pytest

from app.agents.execution_state import (
    AgentExecutionState,
    ExecutionStatus,
)
from app.agents.llm.deadline import ExecutionDeadline
from app.agents.llm.retry_policy import LLMCallBudget
from app.agents.tools.tool_authorization import ToolAuthorization
from app.agents.tools.secure_tool_executor import SecureToolExecutor
from app.models import User, UserRole
from app.schemas.agent_error import AgentException
from app.schemas.agent_output import (
    AgentMessageCode,
    AgentOutput,
    AgentResponseType,
)
from app.schemas.agent_tool import AgentToolName
from app.schemas.agent_tool_result import (
    ToolErrorCode,
    ToolFailure,
)


pytestmark = pytest.mark.unit


def make_state():
    user = User(
        id=uuid4(),
        full_name="Synthetic Customer",
        email="synthetic@example.com",
        password_hash="synthetic-test-hash",
        role=UserRole.CUSTOMER.value,
        is_active=True,
    )

    authorization = ToolAuthorization(
        authenticated_user=user,
        request_id=str(uuid4()),
        conversation_id=uuid4(),
        conversation_owner_id=user.id,
    )

    deadline = ExecutionDeadline(90)

    tool_executor = SecureToolExecutor(
        authorization=authorization,
        check_deadline=deadline.ensure_active,
    )

    return AgentExecutionState(
        authorization=authorization,
        claim_generation=1,
        message="Show my accounts",
        deadline=deadline,
        llm_budget=LLMCallBudget(6),
        tool_budget=tool_executor.execution_budget,
        evidence=tool_executor.execution_evidence,
        tool_executor=tool_executor,
    )

@pytest.fixture
def state():
    return make_state()

@pytest.fixture
def output():
    return AgentOutput(
        response_type=AgentResponseType.GENERAL_RESPONSE,
        message_code=AgentMessageCode.GREETING,
    )


def make_result(state, request_id=None):
    return ToolFailure(
        request_id=request_id or state.context.request_id,
        tool_name=AgentToolName.GET_ACCOUNTS,
        error_code=ToolErrorCode.TOOL_UNAVAILABLE,
    )


def reserve_attempt(state):
    with state.tool_budget.attempt(
        context=state.context
    ):
        pass


def test_initial_state(state):
    assert state.status is ExecutionStatus.INITIALIZED
    assert state.tool_results == ()
    assert state.candidate_output is None
    assert state.reconciliation_required is False
    assert state.llm_budget.used_calls == 0
    assert state.tool_budget.used_calls == 0


def test_trusted_context_identity(state):
    assert state.context is state.authorization.context


def test_request_isolation(state):
    other = make_state()

    assert state.context.request_id != other.context.request_id
    assert state.llm_budget is not other.llm_budget
    assert state.tool_budget is not other.tool_budget
    assert state.evidence is not other.evidence
    assert state.tool_executor is not other.tool_executor

    state.llm_budget.consume()

    assert other.llm_budget.used_calls == 0


def test_context_cannot_be_reassigned(state):
    with pytest.raises(FrozenInstanceError):
        state.authorization = None


def test_message_cannot_be_reassigned(state):
    with pytest.raises(FrozenInstanceError):
        state.message = "Modified message"


def test_sensitive_message_hidden_from_repr(state):
    assert state.message not in repr(state)
    assert str(state.context.user_id) not in repr(state)
    assert str(state.context.request_id) not in repr(state)


@pytest.mark.parametrize(
    "generation",
    [0, -1, True, None, "1", 9223372036854775808],
)
def test_invalid_claim_generation(state, generation):
    with pytest.raises(AgentException):
        replace(state, claim_generation=generation)


@pytest.mark.parametrize(
    "message",
    ["", "   ", None, 123, "x" * 2001, "hello\x00"],
)
def test_invalid_message(state, message):
    with pytest.raises(AgentException):
        replace(state, message=message)


@pytest.mark.parametrize(
    "field_name",
    [
        "authorization",
        "deadline",
        "llm_budget",
        "tool_budget",
        "evidence",
        "tool_executor",
    ],
)
def test_invalid_dependencies(state, field_name):
    with pytest.raises(AgentException):
        replace(state, **{field_name: None})


def test_foreign_evidence_rejected(state):
    other = make_state()

    with pytest.raises(AgentException):
        replace(state, evidence=other.evidence)


def test_used_llm_budget_rejected(state):
    state.llm_budget.consume()

    with pytest.raises(AgentException):
        replace(state)


def test_used_tool_budget_rejected(state):
    reserve_attempt(state)

    with pytest.raises(AgentException):
        replace(state)


def test_start_execution(state):
    state.start()

    assert state.status is ExecutionStatus.RUNNING


def test_cannot_start_twice(state):
    state.start()

    with pytest.raises(AgentException):
        state.start()


def test_result_before_start_rejected(state):
    with pytest.raises(AgentException):
        state.record_tool_result(make_result(state))


def test_record_tool_result(state):
    state.start()
    reserve_attempt(state)

    result = make_result(state)
    state.record_tool_result(result)

    assert state.tool_results == (result,)


def test_foreign_tool_result_rejected(state):
    state.start()
    reserve_attempt(state)

    with pytest.raises(AgentException):
        state.record_tool_result(
            make_result(state, request_id=uuid4())
        )

    assert state.tool_results == ()


def test_invalid_tool_result_rejected(state):
    state.start()
    reserve_attempt(state)

    with pytest.raises(AgentException):
        state.record_tool_result({"invalid": True})


def test_result_without_attempt_rejected(state):
    state.start()

    with pytest.raises(AgentException):
        state.record_tool_result(make_result(state))


def test_excess_result_rejected(state):
    state.start()
    reserve_attempt(state)

    result = make_result(state)
    state.record_tool_result(result)

    with pytest.raises(AgentException):
        state.record_tool_result(result)


def test_result_during_active_attempt_rejected(state):
    state.start()

    with state.tool_budget.attempt(
        context=state.context
    ):
        with pytest.raises(AgentException):
            state.record_tool_result(make_result(state))


def test_result_defensive_copy(state):
    state.start()
    reserve_attempt(state)

    result = make_result(state)
    state.record_tool_result(result)

    returned = state.tool_results[0]

    object.__setattr__(
        returned,
        "request_id",
        uuid4(),
    )

    assert state.tool_results[0].request_id == (
        state.context.request_id
    )


def test_candidate_output(state, output):
    state.start()
    state.set_candidate_output(output)

    assert state.candidate_output == output
    assert state.status is ExecutionStatus.OUTPUT_READY


def test_output_before_start_rejected(state, output):
    with pytest.raises(AgentException):
        state.set_candidate_output(output)


def test_invalid_output_rejected(state):
    state.start()

    with pytest.raises(AgentException):
        state.set_candidate_output({"message": "Invalid"})


def test_invalid_output_combination_rejected(state):
    state.start()

    invalid = AgentOutput.model_construct(
        response_type=AgentResponseType.GENERAL_RESPONSE,
        message_code=AgentMessageCode.CONFIRM_TRANSFER,
    )

    with pytest.raises(AgentException):
        state.set_candidate_output(invalid)


def test_output_during_tool_attempt_rejected(state, output):
    state.start()

    with state.tool_budget.attempt(
        context=state.context
    ):
        with pytest.raises(AgentException):
            state.set_candidate_output(output)


def test_candidate_output_defensive_copy(state, output):
    state.start()
    state.set_candidate_output(output)

    returned = state.candidate_output

    object.__setattr__(
        returned,
        "message_code",
        AgentMessageCode.CONFIRM_TRANSFER,
    )

    assert state.candidate_output.message_code == (
        AgentMessageCode.GREETING
    )


def test_failure_clears_candidate(state, output):
    state.start()
    state.set_candidate_output(output)

    state.fail()

    assert state.status is ExecutionStatus.FAILED
    assert state.candidate_output is None


def test_failure_preserves_results(state):
    state.start()
    reserve_attempt(state)
    state.record_tool_result(make_result(state))

    state.fail()

    assert len(state.tool_results) == 1
    assert state.tool_budget.used_calls == 1


def test_failed_state_cannot_restart(state):
    state.fail()

    with pytest.raises(AgentException):
        state.start()


def test_reconciliation_required(state):
    state.start()
    state.mark_reconciliation_required()

    assert state.reconciliation_required is True
    assert state.status is ExecutionStatus.FAILED


def test_failure_preserves_reconciliation_flag(state):
    state.mark_reconciliation_required()
    state.fail()

    assert state.reconciliation_required is True


def test_unresolved_execution_rejects_output(state, output):
    state.start()
    state.mark_reconciliation_required()

    with pytest.raises(AgentException):
        state.set_candidate_output(output)


def test_evidence_snapshot(state):
    snapshot = state.evidence_snapshot()

    assert snapshot.request_id == state.context.request_id
    assert snapshot.records == ()
    assert snapshot.omitted_attempts == 0


def test_executor_resource_identity(state):
    assert state.tool_executor.context is state.context
    assert state.tool_executor.execution_budget is state.tool_budget
    assert state.tool_executor.execution_evidence is state.evidence


def test_foreign_executor_rejected(state):
    other = make_state()
    with pytest.raises(AgentException):
        replace(state, tool_executor=other.tool_executor)


def test_foreign_budget_rejected(state):
    other = make_state()
    with pytest.raises(AgentException):
        replace(state, tool_budget=other.tool_budget)
