import asyncio
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest

from app.agents.llm.deadline import ExecutionDeadline
from app.agents.llm.retry_policy import LLMCallBudget
from app.agents.execution_state import (
    AgentExecutionState,
    ExecutionStatus,
)
from app.agents.orchestration.gemini_invoker import (
    ExecutionLLMInvoker,
)
from app.agents.tools.tool_authorization import ToolAuthorization
from app.agents.tools.tool_execution_budget import (
    ToolExecutionBudget,
)
from app.agents.tools.tool_execution_evidence import (
    ToolExecutionEvidence,
)
from app.models import User, UserRole
from app.schemas.agent_error import (
    AgentErrorCode,
    AgentException,
)
from app.schemas.agent_output import (
    AgentMessageCode,
    AgentOutput,
    AgentResponseType,
)
from app.agents.llm.gemini_client import GeminiClient

pytestmark = pytest.mark.unit


@pytest.fixture
def output():
    return AgentOutput(
        response_type=AgentResponseType.GENERAL_RESPONSE,
        message_code=AgentMessageCode.GREETING,
    )


@pytest.fixture
def messages():
    from langchain_core.messages import (
        HumanMessage,
        SystemMessage,
    )

    return [
        SystemMessage(content="You are a banking assistant."),
        HumanMessage(content="Hello"),
    ]


@pytest.fixture
def execution_state():
    user = User(
        id=uuid4(),
        full_name="Test Customer",
        email="gemini-invoker@example.com",
        password_hash="test-only-hash",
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

    tool_budget = ToolExecutionBudget(
        authorization=authorization,
        check_deadline=deadline.ensure_active,
    )

    state = AgentExecutionState(
        authorization=authorization,
        claim_generation=1,
        message="Hello",
        deadline=deadline,
        llm_budget=LLMCallBudget(max_calls=6),
        tool_budget=tool_budget,
        evidence=ToolExecutionEvidence(
            authorization=authorization,
            max_calls=tool_budget.max_calls,
        ),
    )

    state.start()

    return state


@pytest.fixture
def gemini_client(output):
    client = Mock(spec=GeminiClient)
    client.invoke_structured = AsyncMock(
        return_value=output
    )
    return client


@pytest.fixture
def invoker(gemini_client):
    return ExecutionLLMInvoker(
        gemini_client=gemini_client
    )


def test_successful_invocation_stores_candidate_output(
    invoker,
    execution_state,
    messages,
    gemini_client,
    output,
):
    result = asyncio.run(
        invoker.invoke(
            state=execution_state,
            messages=messages,
        )
    )

    assert result == output
    assert execution_state.candidate_output == output
    assert execution_state.status is ExecutionStatus.OUTPUT_READY

    gemini_client.invoke_structured.assert_awaited_once_with(
        messages,
        deadline=execution_state.deadline,
        budget=execution_state.llm_budget,
    )


def test_same_execution_budget_is_reused(
    invoker,
    execution_state,
    messages,
    gemini_client,
):
    async def consume_budget(*args, **kwargs):
        kwargs["budget"].consume()
        return gemini_client.invoke_structured.return_value
    gemini_client.invoke_structured.side_effect = consume_budget
    
    asyncio.run(
        invoker.invoke(
            state=execution_state,
            messages=messages,
        )
    )
    
    assert execution_state.llm_budget.used_calls == 1


def test_invocation_rejected_before_execution_starts(
    invoker,
    execution_state,
    messages,
    gemini_client,
):
    state = execution_state

    # Create a fresh state with INITIALIZED status.
    state = AgentExecutionState(
        authorization=state.authorization,
        claim_generation=2,
        message="Another request",
        deadline=ExecutionDeadline(90),
        llm_budget=LLMCallBudget(max_calls=6),
        tool_budget=ToolExecutionBudget(
            authorization=state.authorization,
            check_deadline=lambda: None,
        ),
        evidence=ToolExecutionEvidence(
            authorization=state.authorization,
            max_calls=5,
        ),
    )

    with pytest.raises(AgentException) as error:
        asyncio.run(
            invoker.invoke(
                state=state,
                messages=messages,
            )
        )

    assert error.value.code == AgentErrorCode.INTERNAL_ERROR.value
    gemini_client.invoke_structured.assert_not_awaited()


def test_provider_failure_does_not_store_candidate(
    invoker,
    execution_state,
    messages,
    gemini_client,
):
    gemini_client.invoke_structured.side_effect = AgentException(
        AgentErrorCode.LLM_UNAVAILABLE
    )

    with pytest.raises(AgentException):
        asyncio.run(
            invoker.invoke(
                state=execution_state,
                messages=messages,
            )
        )

    assert execution_state.candidate_output is None
    assert execution_state.status is ExecutionStatus.RUNNING


def test_invalid_output_is_not_stored(
    invoker,
    execution_state,
    messages,
    gemini_client,
):
    gemini_client.invoke_structured.return_value = "invalid"

    with pytest.raises(AgentException) as error:
        asyncio.run(
            invoker.invoke(
                state=execution_state,
                messages=messages,
            )
        )

    assert (
        error.value.code
        == AgentErrorCode.INVALID_LLM_RESPONSE.value
    )

    assert execution_state.candidate_output is None


def test_failed_execution_cannot_accept_candidate(
    invoker,
    execution_state,
    messages,
    gemini_client,
    output,
):
    async def fail_during_invocation(*args, **kwargs):
        execution_state.fail()
        return output

    gemini_client.invoke_structured.side_effect = (
        fail_during_invocation
    )

    with pytest.raises(AgentException) as error:
        asyncio.run(
            invoker.invoke(
                state=execution_state,
                messages=messages,
            )
        )

    assert error.value.code == AgentErrorCode.INTERNAL_ERROR.value
    assert execution_state.status is ExecutionStatus.FAILED
    assert execution_state.candidate_output is None