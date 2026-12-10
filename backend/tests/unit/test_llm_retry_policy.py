import asyncio
from unittest.mock import AsyncMock, Mock, patch

import pytest

from app.agents.llm.deadline import ExecutionDeadline
from app.agents.llm.retry_policy import (
    LLMCallBudget,
    RetryPolicy,
    is_retryable_status,
)
from app.schemas.agent_error import (
    AgentErrorCode,
    AgentException,
)


pytestmark = pytest.mark.unit

SLEEP_PATH = "app.agents.llm.retry_policy.asyncio.sleep"
CLOCK_PATH = "app.agents.llm.deadline.monotonic"


@pytest.fixture
def deadline():
    return ExecutionDeadline(90)


@pytest.fixture
def budget():
    return LLMCallBudget(6)


@pytest.fixture
def policy():
    return RetryPolicy()


@pytest.fixture
def classifier():
    return Mock(return_value=True)


@pytest.mark.parametrize(
    "status",
    [429, 500, 502, 503, 504],
)
def test_retryable_status(status):
    assert is_retryable_status(status) is True


@pytest.mark.parametrize(
    "status",
    [200, 400, 401, 403, 404, 422, True, "503", None],
)
def test_non_retryable_status(status):
    assert is_retryable_status(status) is False


@pytest.mark.parametrize(
    "limit",
    [0, -1, 7, True, None, "6"],
)
def test_invalid_call_budget(limit):
    with pytest.raises(ValueError):
        LLMCallBudget(limit)


@pytest.mark.parametrize(
    "retries",
    [-1, 2, True, None, "1"],
)
def test_invalid_retry_limit(retries):
    with pytest.raises(ValueError):
        RetryPolicy(max_retries=retries)


@pytest.mark.parametrize(
    "delay",
    [
        0,
        -1,
        11,
        True,
        None,
        "1",
        float("inf"),
        float("nan"),
    ],
)
def test_invalid_retry_delay(delay):
    with pytest.raises(ValueError):
        RetryPolicy(retry_delay_seconds=delay)


def test_initial_budget(budget):
    assert budget.used_calls == 0
    assert budget.remaining_calls == 6


def test_budget_consumption(budget):
    budget.consume()

    assert budget.used_calls == 1
    assert budget.remaining_calls == 5


def test_exhausted_budget():
    budget = LLMCallBudget(1)

    budget.consume()

    with pytest.raises(AgentException) as error:
        budget.consume()

    assert (
        error.value.code
        == AgentErrorCode.RATE_LIMIT_EXCEEDED.value
    )
    assert budget.used_calls == 1


def test_success_without_retry(
    policy,
    deadline,
    budget,
    classifier,
):
    operation = AsyncMock(return_value="success")

    result = asyncio.run(
        policy.execute(
            operation,
            deadline=deadline,
            budget=budget,
            is_retryable=classifier,
        )
    )

    assert result == "success"
    assert budget.used_calls == 1

    operation.assert_awaited_once()
    classifier.assert_not_called()


def test_success_after_retry(
    policy,
    deadline,
    budget,
    classifier,
):
    operation = AsyncMock(
        side_effect=[
            ConnectionError("temporary failure"),
            "success",
        ]
    )

    with patch(
        SLEEP_PATH,
        new_callable=AsyncMock,
    ) as sleep:

        result = asyncio.run(
            policy.execute(
                operation,
                deadline=deadline,
                budget=budget,
                is_retryable=classifier,
            )
        )

        sleep.assert_awaited_once_with(1.0)

    assert result == "success"
    assert operation.await_count == 2
    assert budget.used_calls == 2


def test_retry_limit_enforced(
    policy,
    deadline,
    budget,
    classifier,
):
    operation = AsyncMock(
        side_effect=ConnectionError("failure")
    )

    with patch(
        SLEEP_PATH,
        new_callable=AsyncMock,
    ):
        with pytest.raises(ConnectionError):
            asyncio.run(
                policy.execute(
                    operation,
                    deadline=deadline,
                    budget=budget,
                    is_retryable=classifier,
                )
            )

    assert operation.await_count == 2
    assert budget.used_calls == 2


def test_retries_disabled(
    deadline,
    budget,
    classifier,
):
    policy = RetryPolicy(max_retries=0)

    operation = AsyncMock(
        side_effect=ConnectionError("failure")
    )

    with pytest.raises(ConnectionError):
        asyncio.run(
            policy.execute(
                operation,
                deadline=deadline,
                budget=budget,
                is_retryable=classifier,
            )
        )

    operation.assert_awaited_once()

    assert budget.used_calls == 1


def test_non_retryable_failure(
    policy,
    deadline,
    budget,
):
    operation = AsyncMock(
        side_effect=ValueError("invalid response")
    )

    with pytest.raises(ValueError):
        asyncio.run(
            policy.execute(
                operation,
                deadline=deadline,
                budget=budget,
                is_retryable=lambda error: False,
            )
        )

    operation.assert_awaited_once()

    assert budget.used_calls == 1


def test_agent_exception_not_retried(
    policy,
    deadline,
    budget,
    classifier,
):
    operation = AsyncMock(
        side_effect=AgentException(
            AgentErrorCode.INVALID_LLM_RESPONSE
        )
    )

    with pytest.raises(AgentException) as error:
        asyncio.run(
            policy.execute(
                operation,
                deadline=deadline,
                budget=budget,
                is_retryable=classifier,
            )
        )

    assert (
        error.value.code
        == AgentErrorCode.INVALID_LLM_RESPONSE.value
    )

    operation.assert_awaited_once()
    classifier.assert_not_called()


def test_no_retry_when_budget_exhausted(
    policy,
    deadline,
    classifier,
):
    budget = LLMCallBudget(1)

    operation = AsyncMock(
        side_effect=ConnectionError("failure")
    )

    with pytest.raises(ConnectionError):
        asyncio.run(
            policy.execute(
                operation,
                deadline=deadline,
                budget=budget,
                is_retryable=classifier,
            )
        )

    operation.assert_awaited_once()

    assert budget.remaining_calls == 0


def test_exhausted_budget_prevents_operation(
    policy,
    deadline,
    classifier,
):
    budget = LLMCallBudget(1)
    budget.consume()

    operation = AsyncMock()

    with pytest.raises(AgentException) as error:
        asyncio.run(
            policy.execute(
                operation,
                deadline=deadline,
                budget=budget,
                is_retryable=classifier,
            )
        )

    assert (
        error.value.code
        == AgentErrorCode.RATE_LIMIT_EXCEEDED.value
    )

    operation.assert_not_awaited()


def test_expired_deadline_prevents_operation(
    policy,
    budget,
    classifier,
):
    operation = AsyncMock()

    with patch(
        CLOCK_PATH,
        return_value=100.0,
    ) as clock:

        deadline = ExecutionDeadline(90)
        clock.return_value = 190.0

        with pytest.raises(AgentException) as error:
            asyncio.run(
                policy.execute(
                    operation,
                    deadline=deadline,
                    budget=budget,
                    is_retryable=classifier,
                )
            )

    assert error.value.code == AgentErrorCode.TIMEOUT.value
    assert budget.used_calls == 0

    operation.assert_not_awaited()


def test_insufficient_retry_time(
    policy,
    budget,
    classifier,
):
    operation = AsyncMock(
        side_effect=ConnectionError("failure")
    )

    with patch(
        CLOCK_PATH,
        return_value=100.0,
    ) as clock:

        deadline = ExecutionDeadline(90)
        clock.return_value = 189.5

        with pytest.raises(AgentException) as error:
            asyncio.run(
                policy.execute(
                    operation,
                    deadline=deadline,
                    budget=budget,
                    is_retryable=classifier,
                )
            )

    assert error.value.code == AgentErrorCode.TIMEOUT.value

    operation.assert_awaited_once()


def test_deadline_expires_during_retry_delay(
    policy,
    budget,
    classifier,
):
    operation = AsyncMock(
        side_effect=ConnectionError("failure")
    )

    with patch(
        CLOCK_PATH,
        return_value=100.0,
    ) as clock:

        deadline = ExecutionDeadline(90)

        async def expire_deadline(seconds):
            clock.return_value = 190.0

        with patch(
            SLEEP_PATH,
            side_effect=expire_deadline,
        ):
            with pytest.raises(AgentException) as error:
                asyncio.run(
                    policy.execute(
                        operation,
                        deadline=deadline,
                        budget=budget,
                        is_retryable=classifier,
                    )
                )

    assert error.value.code == AgentErrorCode.TIMEOUT.value
    assert budget.used_calls == 1

    operation.assert_awaited_once()


def test_external_cancellation_preserved(
    policy,
    deadline,
    budget,
    classifier,
):
    operation = AsyncMock(
        side_effect=asyncio.CancelledError()
    )

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(
            policy.execute(
                operation,
                deadline=deadline,
                budget=budget,
                is_retryable=classifier,
            )
        )

    operation.assert_awaited_once()
    classifier.assert_not_called()


def test_shared_budget_across_invocations(
    policy,
    deadline,
    classifier,
):
    budget = LLMCallBudget(2)

    operation = AsyncMock(return_value="success")

    async def scenario():
        for _ in range(2):
            await policy.execute(
                operation,
                deadline=deadline,
                budget=budget,
                is_retryable=classifier,
            )

        with pytest.raises(AgentException) as error:
            await policy.execute(
                operation,
                deadline=deadline,
                budget=budget,
                is_retryable=classifier,
            )

        assert (
            error.value.code
            == AgentErrorCode.RATE_LIMIT_EXCEEDED.value
        )

    asyncio.run(scenario())

    assert operation.await_count == 2
    assert budget.used_calls == 2
    assert budget.remaining_calls == 0