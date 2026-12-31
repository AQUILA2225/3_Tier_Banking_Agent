
from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest

from app.agents.execution_state import ExecutionStatus
from app.agents.llm.retry_policy import LLMCallBudget
from app.agents.orchestration.decision_router import (
    AgentDecision,
    AgentDecisionKind,
)
from app.agents.orchestration.execution_loop import (
    IterativeAgentExecutionLoop,
)
from app.agents.tools.secure_tool_executor import ExecutedToolCall
from app.agents.tools.tool_execution_evidence import ToolExecutionState
from app.schemas.agent_error import AgentErrorCode, AgentException
from app.schemas.agent_tool import (
    AgentToolName,
    GetAccountsArguments,
)


class FakeExecutionState:
    def __init__(self):
        self.status = ExecutionStatus.INITIALIZED
        self.claim_generation = 1
        self.context = SimpleNamespace(
            user_id=uuid4(),
            conversation_id=uuid4(),
            request_id=uuid4(),
        )
        self.deadline = SimpleNamespace(
            ensure_active=Mock()
        )
        self.llm_budget = LLMCallBudget(max_calls=6)
        self.reconciliation_required = False
        self.recorded_results = []

        self.tool_executor = SimpleNamespace(
            execute_async=AsyncMock(),
            requires_reconciliation=False,
        )

    def start(self):
        assert self.status is ExecutionStatus.INITIALIZED
        self.status = ExecutionStatus.RUNNING

    def record_tool_result(self, result):
        assert self.status is ExecutionStatus.RUNNING
        self.recorded_results.append(result)

    def mark_reconciliation_required(self):
        self.reconciliation_required = True
        self.status = ExecutionStatus.FAILED

    def fail(self):
        self.status = ExecutionStatus.FAILED


def make_loop(state, decisions, verified_outcome=None):
    memory = SimpleNamespace(
        build_for_execution=Mock(return_value=[])
    )

    invoker = SimpleNamespace(
        invoke=AsyncMock()
    )

    router = SimpleNamespace(
        route=Mock(side_effect=decisions)
    )

    verifier = SimpleNamespace(
        verify=Mock(return_value=verified_outcome)
    )

    claims = SimpleNamespace(
        require_current=Mock()
    )

    loop = IterativeAgentExecutionLoop(
        memory=memory,
        invoker=invoker,
        router=router,
        verifier=verifier,
        claims=claims,
    )

    return loop, memory, invoker, router, verifier, claims


def make_outcome(state=ToolExecutionState.SUCCEEDED):
    return ExecutedToolCall(
        evidence_id=uuid4(),
        state=state,
        result=object(),
        requires_reconciliation=(
            state is ToolExecutionState.UNCERTAIN
        ),
    )


def test_final_response_returns_without_tool_execution():
    state = FakeExecutionState()
    expected_output = object()

    decision = AgentDecision(
        kind=AgentDecisionKind.RESPOND,
        output=expected_output,
    )

    loop, memory, invoker, router, verifier, claims = make_loop(
        state,
        [decision],
    )

    async def invoke(*, state, messages):
        state.status = ExecutionStatus.OUTPUT_READY
        return expected_output

    invoker.invoke.side_effect = invoke

    result = asyncio.run(loop.execute(state))

    assert result is expected_output
    assert state.status is ExecutionStatus.OUTPUT_READY

    state.tool_executor.execute_async.assert_not_called()
    verifier.verify.assert_not_called()

    memory.build_for_execution.assert_called_once()
    claims.require_current.assert_called()


def test_tool_result_is_verified_before_recording():
    state = FakeExecutionState()

    tool_result = object()
    outcome = make_outcome()

    call_decision = AgentDecision(
        kind=AgentDecisionKind.CALL_TOOL,
        output=None,
        tool_name=AgentToolName.GET_ACCOUNTS,
        arguments=GetAccountsArguments(),
    )

    final_output = object()

    response_decision = AgentDecision(
        kind=AgentDecisionKind.RESPOND,
        output=final_output,
    )

    loop, memory, invoker, router, verifier, claims = make_loop(
        state,
        [call_decision, response_decision],
        verified_outcome=SimpleNamespace(result=tool_result),
    )

    state.tool_executor.execute_async.return_value = outcome

    invocation_count = 0

    async def invoke(*, state, messages):
        nonlocal invocation_count
        invocation_count += 1

        if invocation_count == 2:
            state.status = ExecutionStatus.OUTPUT_READY

        return object()

    invoker.invoke.side_effect = invoke

    result = asyncio.run(loop.execute(state))

    assert result is final_output

    state.tool_executor.execute_async.assert_awaited_once()
    verifier.verify.assert_called_once()

    assert state.recorded_results == [tool_result]

    assert memory.build_for_execution.call_count == 2
    assert claims.require_current.call_count >= 2


def test_uncertain_execution_stops_loop():
    state = FakeExecutionState()

    outcome = make_outcome(
        ToolExecutionState.UNCERTAIN
    )

    decision = AgentDecision(
        kind=AgentDecisionKind.CALL_TOOL,
        output=None,
        tool_name=AgentToolName.GET_ACCOUNTS,
        arguments=GetAccountsArguments(),
    )

    loop, memory, invoker, router, verifier, claims = make_loop(
        state,
        [decision],
    )

    state.tool_executor.execute_async.return_value = outcome
    state.tool_executor.requires_reconciliation = True

    with pytest.raises(AgentException) as exc_info:
        asyncio.run(loop.execute(state))

    assert exc_info.value.code == AgentErrorCode.INTERNAL_ERROR.value

    assert state.reconciliation_required is True
    assert state.status is ExecutionStatus.FAILED

    verifier.verify.assert_not_called()
    assert state.recorded_results == []

    invoker.invoke.assert_awaited_once()


def test_claim_is_checked_before_model_invocation():
    state = FakeExecutionState()

    decision = AgentDecision(
        kind=AgentDecisionKind.RESPOND,
        output=object(),
    )

    loop, memory, invoker, router, verifier, claims = make_loop(
        state,
        [decision],
    )

    async def invoke(*, state, messages):
        state.status = ExecutionStatus.OUTPUT_READY
        return object()

    invoker.invoke.side_effect = invoke

    asyncio.run(loop.execute(state))

    assert claims.require_current.call_count == 3
    invoker.invoke.assert_awaited_once()


def test_invalid_tool_arguments_fail_closed():
    state = FakeExecutionState()

    decision = AgentDecision(
        kind=AgentDecisionKind.CALL_TOOL,
        output=None,
        tool_name=AgentToolName.GET_ACCOUNTS,
        arguments={"unexpected": object()},
    )

    loop, memory, invoker, router, verifier, claims = make_loop(
        state,
        [decision],
    )

    with pytest.raises(AgentException) as exc_info:
        asyncio.run(loop.execute(state))

    assert (
        exc_info.value.code
        == AgentErrorCode.INVALID_LLM_RESPONSE.value
    )

    assert state.status is ExecutionStatus.FAILED
    state.tool_executor.execute_async.assert_not_called()
    verifier.verify.assert_not_called()


def test_deadline_expiry_after_tool_prevents_next_model_invocation():
    state = FakeExecutionState()

    tool_result = object()
    outcome = make_outcome()

    call_decision = AgentDecision(
        kind=AgentDecisionKind.CALL_TOOL,
        output=None,
        tool_name=AgentToolName.GET_ACCOUNTS,
        arguments=GetAccountsArguments(),
    )

    loop, memory, invoker, router, verifier, claims = make_loop(
        state,
        [call_decision],
        verified_outcome=SimpleNamespace(result=tool_result),
    )

    async def execute_tool(**kwargs):
        state.deadline.ensure_active.side_effect = AgentException(
            AgentErrorCode.TIMEOUT
        )
        return outcome

    state.tool_executor.execute_async.side_effect = execute_tool

    invoker.invoke.return_value = object()

    with pytest.raises(AgentException) as exc_info:
        asyncio.run(loop.execute(state))

    assert exc_info.value.code == AgentErrorCode.TIMEOUT.value
    assert state.status is ExecutionStatus.FAILED

    state.tool_executor.execute_async.assert_awaited_once()
    verifier.verify.assert_not_called()
    assert state.recorded_results == []

    invoker.invoke.assert_awaited_once()
    memory.build_for_execution.assert_called_once()


def test_llm_budget_exhaustion_prevents_next_provider_invocation():
    state = FakeExecutionState()
    state.llm_budget = LLMCallBudget(max_calls=1)

    tool_result = object()
    outcome = make_outcome()

    call_decision = AgentDecision(
        kind=AgentDecisionKind.CALL_TOOL,
        output=None,
        tool_name=AgentToolName.GET_ACCOUNTS,
        arguments=GetAccountsArguments(),
    )

    loop, memory, invoker, router, verifier, claims = make_loop(
        state,
        [call_decision],
        verified_outcome=SimpleNamespace(result=tool_result),
    )

    state.tool_executor.execute_async.return_value = outcome

    provider_invocations = 0

    async def invoke(*, state, messages):
        nonlocal provider_invocations

        # The same request-local budget is consumed for each invocation.
        state.llm_budget.consume()

        # This represents the provider call. It must not run after
        # the shared budget has been exhausted.
        provider_invocations += 1
        return object()

    invoker.invoke.side_effect = invoke

    with pytest.raises(AgentException) as exc_info:
        asyncio.run(loop.execute(state))

    assert (
        exc_info.value.code
        == AgentErrorCode.RATE_LIMIT_EXCEEDED.value
    )

    assert state.status is ExecutionStatus.FAILED

    # Only the first provider invocation was admitted.
    assert provider_invocations == 1

    # The second orchestration attempt was rejected by the budget.
    assert invoker.invoke.await_count == 2

    assert state.llm_budget.used_calls == 1

    state.tool_executor.execute_async.assert_awaited_once()
    verifier.verify.assert_called_once()
    assert state.recorded_results == [tool_result]

def test_tool_budget_exhaustion_stops_orchestration_loop():
    state = FakeExecutionState()

    first_tool_result = object()
    first_outcome = make_outcome()

    call_decision = AgentDecision(
        kind=AgentDecisionKind.CALL_TOOL,
        output=None,
        tool_name=AgentToolName.GET_ACCOUNTS,
        arguments=GetAccountsArguments(),
    )

    loop, memory, invoker, router, verifier, claims = make_loop(
        state,
        [call_decision, call_decision],
        verified_outcome=SimpleNamespace(result=first_tool_result),
    )

    state.tool_executor.execute_async.side_effect = [
        first_outcome,
        AgentException(AgentErrorCode.RATE_LIMIT_EXCEEDED),
    ]

    invoker.invoke.return_value = object()

    with pytest.raises(AgentException) as exc_info:
        asyncio.run(loop.execute(state))

    assert (
        exc_info.value.code
        == AgentErrorCode.RATE_LIMIT_EXCEEDED.value
    )

    # The orchestration must fail safely.
    assert state.status is ExecutionStatus.FAILED

    # Two tool attempts reached the secure executor:
    # one succeeded and the next was rejected.
    assert state.tool_executor.execute_async.await_count == 2

    # Only the successful tool result was verified and recorded.
    verifier.verify.assert_called_once()
    assert state.recorded_results == [first_tool_result]

    # No third model invocation or additional tool execution occurred.
    assert invoker.invoke.await_count == 2
    assert memory.build_for_execution.call_count == 2
