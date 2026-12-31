from dataclasses import replace
from uuid import uuid4

import pytest

from app.agents.execution_state import (
    AgentExecutionState,
    ExecutionStatus,
)
from app.agents.llm.deadline import ExecutionDeadline
from app.agents.llm.retry_policy import LLMCallBudget
from app.agents.orchestration.tool_result_verifier import (
    ToolResultVerifier,
)
from app.agents.tools.secure_tool_executor import (
    ExecutedToolCall,
    SecureToolExecutor,
)
from app.agents.tools.tool_authorization import ToolAuthorization
from app.agents.tools.tool_execution_evidence import (
    ToolEvidenceSnapshot,
    ToolExecutionRecord,
    ToolExecutionState,
    ToolExecutionEvidence,
)
from app.models import User, UserRole
from app.schemas.agent_error import AgentException
from app.schemas.agent_tool import AgentToolName
from app.schemas.agent_tool_result import (
    AccountsSuccess,
    GetAccountsResult,
    ToolErrorCode,
    ToolFailure,
)

pytestmark = pytest.mark.unit


@pytest.fixture
def state(monkeypatch):
    user = User(
        id=uuid4(),
        full_name="Verifier Customer",
        email="verifier@example.com",
        password_hash="test",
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

    executor = SecureToolExecutor(
        authorization=authorization,
        check_deadline=deadline.ensure_active,
    )

    result_state = AgentExecutionState(
        authorization=authorization,
        claim_generation=1,
        message="Show my accounts",
        deadline=deadline,
        llm_budget=LLMCallBudget(6),
        tool_budget=executor.execution_budget,
        evidence=executor.execution_evidence,
        tool_executor=executor,
    )

    result_state.start()

    return result_state


def make_success(state):
    return AccountsSuccess(
        request_id=state.context.request_id,
        tool_name=AgentToolName.GET_ACCOUNTS,
        data=GetAccountsResult(accounts=()),
    )


def make_failure(state):
    return ToolFailure(
        request_id=state.context.request_id,
        tool_name=AgentToolName.GET_ACCOUNTS,
        error_code=ToolErrorCode.TOOL_UNAVAILABLE,
    )


def install_snapshot(monkeypatch, state, snapshot):
    def fake_snapshot(self, *, context):
        assert context is state.context
        return snapshot

    monkeypatch.setattr(
        ToolExecutionEvidence,
        "snapshot",
        fake_snapshot,
    )


def make_evidence(state, result, execution_state):
    return ToolExecutionRecord(
        evidence_id=uuid4(),
        request_id=state.context.request_id,
        conversation_id=state.context.conversation_id,
        user_id=state.context.user_id,
        proposed_tool=AgentToolName.GET_ACCOUNTS,
        state=execution_state,
        attempt_number=1,
        tool_name=AgentToolName.GET_ACCOUNTS,
        dispatched=True,
        operation_id=None,
        requires_reconciliation=False,
        result=result,
        error_code=None,
    )


def make_outcome(record, result, execution_state):
    return ExecutedToolCall(
        evidence_id=record.evidence_id,
        state=execution_state,
        result=result,
        requires_reconciliation=False,
    )


def install_budget_usage(state):
    with state.tool_budget.attempt(context=state.context):
        pass


def test_verified_success_is_accepted(state, monkeypatch):
    install_budget_usage(state)

    result = make_success(state)
    record = make_evidence(
        state,
        result,
        ToolExecutionState.SUCCEEDED,
    )
    snapshot = ToolEvidenceSnapshot(
        request_id=state.context.request_id,
        records=(record,),
    )
    outcome = make_outcome(
        record,
        result,
        ToolExecutionState.SUCCEEDED,
    )

    install_snapshot(monkeypatch, state, snapshot)

    verified = ToolResultVerifier.verify(
        state=state,
        expected_tool=AgentToolName.GET_ACCOUNTS,
        outcome=outcome,
    )

    assert verified is outcome


def test_verified_read_failure_is_accepted(state, monkeypatch):
    install_budget_usage(state)

    result = make_failure(state)
    record = make_evidence(
        state,
        result,
        ToolExecutionState.FAILED,
    )
    snapshot = ToolEvidenceSnapshot(
        request_id=state.context.request_id,
        records=(record,),
    )
    outcome = make_outcome(
        record,
        result,
        ToolExecutionState.FAILED,
    )

    install_snapshot(monkeypatch, state, snapshot)

    verified = ToolResultVerifier.verify(
        state=state,
        expected_tool=AgentToolName.GET_ACCOUNTS,
        outcome=outcome,
    )

    assert verified.result == result


@pytest.mark.parametrize(
    "tampering",
    [
        "missing",
        "duplicate",
        "wrong_request",
        "wrong_user",
        "wrong_conversation",
        "wrong_tool",
        "not_dispatched",
        "wrong_state",
        "wrong_result",
        "omitted_attempt",
        "blocked",
    ],
)
def test_evidence_tampering_is_rejected(
    state,
    monkeypatch,
    tampering,
):
    install_budget_usage(state)

    result = make_success(state)
    record = make_evidence(
        state,
        result,
        ToolExecutionState.SUCCEEDED,
    )
    outcome = make_outcome(
        record,
        result,
        ToolExecutionState.SUCCEEDED,
    )

    if tampering == "missing":
        records = ()
        omitted = 0
    elif tampering == "duplicate":
        records = (record, record)
        omitted = 0
    elif tampering == "wrong_request":
        records = (replace(record, request_id=uuid4()),)
        omitted = 0
    elif tampering == "wrong_user":
        records = (replace(record, user_id=uuid4()),)
        omitted = 0
    elif tampering == "wrong_conversation":
        records = (replace(record, conversation_id=uuid4()),)
        omitted = 0
    elif tampering == "wrong_tool":
        records = (
            replace(
                record,
                proposed_tool=AgentToolName.GET_BENEFICIARIES,
            ),
        )
        omitted = 0
    elif tampering == "not_dispatched":
        records = (replace(record, dispatched=False),)
        omitted = 0
    elif tampering == "wrong_state":
        records = (
            replace(record, state=ToolExecutionState.FAILED),
        )
        omitted = 0
    elif tampering == "wrong_result":
        records = (replace(record, result=make_failure(state)),)
        omitted = 0
    elif tampering == "omitted_attempt":
        records = (record,)
        omitted = 1
    else:
        records = (
            replace(
                record,
                state=ToolExecutionState.BLOCKED,
                dispatched=False,
                result=None,
            ),
        )
        omitted = 0

    snapshot = ToolEvidenceSnapshot(
        request_id=state.context.request_id,
        records=records,
        omitted_attempts=omitted,
    )

    install_snapshot(monkeypatch, state, snapshot)

    with pytest.raises(AgentException):
        ToolResultVerifier.verify(
            state=state,
            expected_tool=AgentToolName.GET_ACCOUNTS,
            outcome=outcome,
        )


def test_outcome_result_tampering_is_rejected(state, monkeypatch):
    install_budget_usage(state)

    result = make_success(state)
    record = make_evidence(
        state,
        result,
        ToolExecutionState.SUCCEEDED,
    )
    snapshot = ToolEvidenceSnapshot(
        request_id=state.context.request_id,
        records=(record,),
    )

    altered_outcome = make_outcome(
        record,
        make_failure(state),
        ToolExecutionState.SUCCEEDED,
    )

    install_snapshot(monkeypatch, state, snapshot)

    with pytest.raises(AgentException):
        ToolResultVerifier.verify(
            state=state,
            expected_tool=AgentToolName.GET_ACCOUNTS,
            outcome=altered_outcome,
        )


def test_wrong_expected_tool_is_rejected(state, monkeypatch):
    install_budget_usage(state)

    result = make_success(state)
    record = make_evidence(
        state,
        result,
        ToolExecutionState.SUCCEEDED,
    )
    snapshot = ToolEvidenceSnapshot(
        request_id=state.context.request_id,
        records=(record,),
    )
    outcome = make_outcome(
        record,
        result,
        ToolExecutionState.SUCCEEDED,
    )

    install_snapshot(monkeypatch, state, snapshot)

    with pytest.raises(AgentException):
        ToolResultVerifier.verify(
            state=state,
            expected_tool=AgentToolName.GET_BENEFICIARIES,
            outcome=outcome,
        )


def test_verification_requires_running_state(state, monkeypatch):
    install_budget_usage(state)

    result = make_success(state)
    record = make_evidence(
        state,
        result,
        ToolExecutionState.SUCCEEDED,
    )
    snapshot = ToolEvidenceSnapshot(
        request_id=state.context.request_id,
        records=(record,),
    )
    outcome = make_outcome(
        record,
        result,
        ToolExecutionState.SUCCEEDED,
    )

    install_snapshot(monkeypatch, state, snapshot)

    object.__setattr__(
        state,
        "_status",
        ExecutionStatus.FAILED,
    )

    with pytest.raises(AgentException):
        ToolResultVerifier.verify(
            state=state,
            expected_tool=AgentToolName.GET_ACCOUNTS,
            outcome=outcome,
        )