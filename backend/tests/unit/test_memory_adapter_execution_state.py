
"""Unit tests for trusted agent memory adapter execution state."""

from unittest.mock import Mock
from uuid import uuid4

import pytest
from langchain_core.messages import HumanMessage

from app.agents.execution_state import (
    AgentExecutionState,
    ExecutionStatus,
)
from app.agents.llm.deadline import ExecutionDeadline
from app.agents.memory_adapter import LangChainMemoryAdapter
from app.schemas.agent_context import AgentExecutionContext
from app.schemas.agent_error import (
    AgentErrorCode,
    AgentException,
)
from app.agents.tools.tool_authorization import ToolAuthorization


@pytest.fixture
def execution_state():
    context = AgentExecutionContext(
        user_id=uuid4(),
        request_id=uuid4(),
        conversation_id=uuid4(),
    )

    authorization = Mock(spec=ToolAuthorization)
    authorization.context = context
    authorization.validate_context.return_value = None

    deadline = Mock(spec=ExecutionDeadline)
    deadline.ensure_active.return_value = None

    state = object.__new__(AgentExecutionState)

    object.__setattr__(state, "authorization", authorization)
    object.__setattr__(state, "deadline", deadline)
    object.__setattr__(state, "message", "Show my account balance")
    object.__setattr__(state, "_tool_results", ())
    object.__setattr__(
        state,
        "_status",
        ExecutionStatus.INITIALIZED,
    )

    return state


def make_adapter():
    adapter = LangChainMemoryAdapter(
        Mock(),
        count_tokens=lambda _: 100,
    )
    adapter.history.load_history = Mock(return_value=())
    return adapter


def test_build_for_initialized_execution(execution_state):
    adapter = make_adapter()
    expected = [HumanMessage(content="prepared")]

    context = execution_state.authorization.context

    # Ignore any validation performed while preparing the test.
    execution_state.authorization.validate_context.reset_mock()

    adapter.build_messages = Mock(return_value=expected)

    result = adapter.build_for_execution(state=execution_state)

    assert result == expected

    execution_state.authorization.validate_context.assert_called_once_with(
        context
    )

    execution_state.deadline.ensure_active.assert_called()
    adapter.build_messages.assert_called_once_with(
        user_id=context.user_id,
        conversation_id=context.conversation_id,
        request_id=context.request_id,
        message="Show my account balance",
        tool_results=(),
    )


def test_build_for_running_execution(execution_state):
    adapter = make_adapter()
    object.__setattr__(
        execution_state,
        "_status",
        ExecutionStatus.RUNNING,
    )

    adapter.build_messages = Mock(return_value=[])

    assert adapter.build_for_execution(state=execution_state) == []


@pytest.mark.parametrize(
    "status",
    [
        ExecutionStatus.OUTPUT_READY,
        ExecutionStatus.FAILED,
    ],
)
def test_terminal_execution_status_rejected(execution_state, status):
    adapter = make_adapter()
    adapter.build_messages = Mock()
    object.__setattr__(execution_state, "_status", status)

    with pytest.raises(AgentException) as exc:
        adapter.build_for_execution(state=execution_state)

    assert exc.value.code == AgentErrorCode.INTERNAL_ERROR.value
    adapter.build_messages.assert_not_called()


def test_invalid_state_type_rejected():
    adapter = make_adapter()

    with pytest.raises(AgentException) as exc:
        adapter.build_for_execution(state=object())

    assert exc.value.code == AgentErrorCode.INVALID_REQUEST.value


def test_expired_deadline_stops_before_history(execution_state):
    adapter = make_adapter()
    execution_state.deadline.ensure_active.side_effect = AgentException(
        AgentErrorCode.TIMEOUT
    )

    with pytest.raises(AgentException) as exc:
        adapter.build_for_execution(state=execution_state)

    assert exc.value.code == AgentErrorCode.TIMEOUT.value
    adapter.history.load_history.assert_not_called()


def test_authorization_context_failure_stops_prompt(execution_state):
    adapter = make_adapter()
    execution_state.authorization.validate_context.side_effect = (
        AgentException(AgentErrorCode.ACCESS_DENIED)
    )

    with pytest.raises(AgentException) as exc:
        adapter.build_for_execution(state=execution_state)

    assert exc.value.code == AgentErrorCode.ACCESS_DENIED.value
    adapter.history.load_history.assert_not_called()


def test_prompt_failure_propagates(execution_state):
    adapter = make_adapter()
    adapter.build_messages = Mock(
        side_effect=AgentException(AgentErrorCode.INVALID_REQUEST)
    )

    with pytest.raises(AgentException):
        adapter.build_for_execution(state=execution_state)


def test_deadline_checked_after_prompt_construction(execution_state):
    adapter = make_adapter()
    adapter.build_messages = Mock(return_value=[])

    execution_state.deadline.ensure_active.side_effect = [
        None,
        AgentException(AgentErrorCode.TIMEOUT),
    ]

    with pytest.raises(AgentException) as exc:
        adapter.build_for_execution(state=execution_state)

    assert exc.value.code == AgentErrorCode.TIMEOUT.value
    adapter.build_messages.assert_called_once()


def test_prompt_construction_does_not_change_execution_state(
    execution_state,
):
    adapter = make_adapter()
    adapter.build_messages = Mock(return_value=[])

    original_status = execution_state.status
    original_results = execution_state.tool_results

    adapter.build_for_execution(state=execution_state)

    assert execution_state.status == original_status
    assert execution_state.tool_results == original_results
