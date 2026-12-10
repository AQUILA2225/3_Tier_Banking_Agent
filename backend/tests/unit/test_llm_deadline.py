import asyncio
from dataclasses import FrozenInstanceError
from unittest.mock import AsyncMock, Mock, patch

import pytest

from langchain_core.messages import HumanMessage

from app.agents.llm.deadline import ExecutionDeadline
from app.agents.llm.gemini_client import GeminiClient
from app.schemas.agent_error import AgentErrorCode, AgentException
from app.schemas.agent_output import (
    AgentMessageCode,
    AgentOutput,
    AgentResponseType,
)


pytestmark = pytest.mark.unit

CLOCK_PATH = "app.agents.llm.deadline.monotonic"


@pytest.fixture
def clock():
    with patch(CLOCK_PATH, return_value=100.0) as mocked:
        yield mocked


@pytest.fixture
def config():
    settings = Mock()

    settings.agent_deadline_seconds = 90
    settings.gemini_timeout_seconds = 60

    return settings


@pytest.fixture
def provider():
    client = Mock()

    runnable = Mock()

    runnable.ainvoke = AsyncMock(
        return_value={
            "parsed": AgentOutput(
                response_type=AgentResponseType.GENERAL_RESPONSE,
                message_code=AgentMessageCode.GREETING,
            ),
            "parsing_error": None,
        }
    )

    client.with_structured_output.return_value = runnable

    return client


@pytest.fixture
def messages():
    return [HumanMessage(content="Hello")]


def test_initial_remaining_time(clock):
    deadline = ExecutionDeadline(90)

    assert deadline.remaining_seconds == 90
    assert deadline.is_expired is False


def test_elapsed_time_reduces_budget(clock):
    deadline = ExecutionDeadline(90)

    clock.return_value = 125.0

    assert deadline.remaining_seconds == 65


def test_remaining_time_never_negative(clock):
    deadline = ExecutionDeadline(90)

    clock.return_value = 200.0

    assert deadline.remaining_seconds == 0
    assert deadline.is_expired is True


def test_exact_deadline_expiration(clock):
    deadline = ExecutionDeadline(90)

    clock.return_value = 190.0

    assert deadline.is_expired is True


def test_active_deadline(clock):
    deadline = ExecutionDeadline(90)

    deadline.ensure_active()


def test_expired_deadline_rejected(clock):
    deadline = ExecutionDeadline(90)

    clock.return_value = 190.0

    with pytest.raises(AgentException) as error:
        deadline.ensure_active()

    assert error.value.code == AgentErrorCode.TIMEOUT.value


def test_provider_timeout_selected(clock):
    deadline = ExecutionDeadline(90)

    assert deadline.invocation_timeout(60) == 60


def test_remaining_budget_selected(clock):
    deadline = ExecutionDeadline(90)

    clock.return_value = 170.0

    assert deadline.invocation_timeout(60) == 20


def test_expired_invocation_rejected(clock):
    deadline = ExecutionDeadline(90)

    clock.return_value = 191.0

    with pytest.raises(AgentException) as error:
        deadline.invocation_timeout(60)

    assert error.value.code == AgentErrorCode.TIMEOUT.value


@pytest.mark.parametrize(
    "invalid_timeout",
    [
        0,
        -1,
        True,
        False,
        None,
        "90",
        float("inf"),
        float("-inf"),
        float("nan"),
    ],
)
def test_invalid_deadline_rejected(invalid_timeout):
    with pytest.raises(ValueError):
        ExecutionDeadline(invalid_timeout)


@pytest.mark.parametrize(
    "invalid_timeout",
    [
        0,
        -1,
        True,
        None,
        "60",
        float("inf"),
        float("nan"),
    ],
)
def test_invalid_provider_timeout_rejected(
    clock,
    invalid_timeout,
):
    deadline = ExecutionDeadline(90)

    with pytest.raises(ValueError):
        deadline.invocation_timeout(invalid_timeout)


def test_deadline_is_immutable(clock):
    deadline = ExecutionDeadline(90)

    with pytest.raises(FrozenInstanceError):
        deadline.timeout_seconds = 180


def test_create_deadline_from_settings(
    clock,
    config,
    provider,
):
    client = GeminiClient(
        config,
        client=provider,
    )

    deadline = client.create_deadline()

    assert deadline.remaining_seconds == 90


def test_expired_deadline_prevents_provider_call(
    clock,
    config,
    provider,
    messages,
):
    client = GeminiClient(
        config,
        client=provider,
    )

    deadline = client.create_deadline()

    clock.return_value = 190.0

    with pytest.raises(AgentException) as error:
        asyncio.run(
            client.invoke_structured(
                messages,
                deadline=deadline,
            )
        )

    assert error.value.code == AgentErrorCode.TIMEOUT.value

    provider.with_structured_output.assert_not_called()


def test_invalid_deadline_type(
    config,
    provider,
    messages,
):
    client = GeminiClient(
        config,
        client=provider,
    )

    with pytest.raises(AgentException) as error:
        asyncio.run(
            client.invoke_structured(
                messages,
                deadline="invalid",
            )
        )

    assert (
        error.value.code
        == AgentErrorCode.INVALID_REQUEST.value
    )

    provider.with_structured_output.assert_not_called()


def test_shared_deadline_across_invocations(
    clock,
    config,
    provider,
    messages,
):
    client = GeminiClient(
        config,
        client=provider,
    )

    deadline = client.create_deadline()

    async def scenario():
        await client.invoke_structured(
            messages,
            deadline=deadline,
        )

        clock.return_value = 170.0

        assert deadline.remaining_seconds == 20

        await client.invoke_structured(
            messages,
            deadline=deadline,
        )

        clock.return_value = 190.0

        with pytest.raises(AgentException) as error:
            await client.invoke_structured(
                messages,
                deadline=deadline,
            )

        assert (
            error.value.code
            == AgentErrorCode.TIMEOUT.value
        )

    asyncio.run(scenario())

    runnable = provider.with_structured_output.return_value

    assert runnable.ainvoke.await_count == 2


def test_timeout_error_is_sanitized(
    config,
    provider,
    messages,
):
    runnable = provider.with_structured_output.return_value

    runnable.ainvoke.side_effect = TimeoutError(
        "synthetic-sensitive-provider-error"
    )

    client = GeminiClient(
        config,
        client=provider,
    )

    with pytest.raises(AgentException) as error:
        asyncio.run(
            client.invoke_structured(messages)
        )

    assert error.value.code == AgentErrorCode.TIMEOUT.value
    assert error.value.status_code == 504

    assert (
        "synthetic-sensitive-provider-error"
        not in str(error.value)
    )

    runnable.ainvoke.assert_awaited_once()


def test_actual_async_timeout(
    config,
    provider,
    messages,
):
    config.gemini_timeout_seconds = 0.01

    cancelled = False

    async def slow_response(*args, **kwargs):
        nonlocal cancelled

        try:
            await asyncio.Event().wait()
        finally:
            cancelled = True

    runnable = provider.with_structured_output.return_value

    runnable.ainvoke.side_effect = slow_response

    client = GeminiClient(
        config,
        client=provider,
    )

    with pytest.raises(AgentException) as error:
        asyncio.run(
            client.invoke_structured(messages)
        )

    assert error.value.code == AgentErrorCode.TIMEOUT.value
    assert cancelled is True


def test_expiration_after_provider_response(
    clock,
    config,
    provider,
    messages,
):
    runnable = provider.with_structured_output.return_value

    result = runnable.ainvoke.return_value

    async def late_response(*args, **kwargs):
        clock.return_value = 191.0

        return result

    runnable.ainvoke.side_effect = late_response

    client = GeminiClient(
        config,
        client=provider,
    )

    deadline = client.create_deadline()

    with pytest.raises(AgentException) as error:
        asyncio.run(
            client.invoke_structured(
                messages,
                deadline=deadline,
            )
        )

    assert error.value.code == AgentErrorCode.TIMEOUT.value


def test_external_cancellation_preserved(
    config,
    provider,
    messages,
):
    runnable = provider.with_structured_output.return_value

    runnable.ainvoke.side_effect = asyncio.CancelledError()

    client = GeminiClient(
        config,
        client=provider,
    )

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(
            client.invoke_structured(messages)
        )