import asyncio
import math
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import TypeVar

from app.agents.llm.deadline import ExecutionDeadline
from app.schemas.agent_error import AgentErrorCode, AgentException


T = TypeVar("T")

RETRYABLE_HTTP_STATUSES = frozenset({
    429,
    500,
    502,
    503,
    504,
})


def is_retryable_status(status_code: int) -> bool:
    return (
        type(status_code) is int
        and status_code in RETRYABLE_HTTP_STATUSES
    )


@dataclass(slots=True)
class LLMCallBudget:
    """Track provider attempts for one agent execution."""

    max_calls: int = 6

    _used_calls: int = field(
        default=0,
        init=False,
        repr=False,
    )

    def __post_init__(self) -> None:
        if (
            type(self.max_calls) is not int
            or not 1 <= self.max_calls <= 6
        ):
            raise ValueError("Invalid LLM call limit.")

    @property
    def used_calls(self) -> int:
        return self._used_calls

    @property
    def remaining_calls(self) -> int:
        return max(
            0,
            self.max_calls - self._used_calls,
        )

    def consume(self) -> None:
        if self.remaining_calls <= 0:
            raise AgentException(
                AgentErrorCode.RATE_LIMIT_EXCEEDED
            )

        self._used_calls += 1


@dataclass(frozen=True, slots=True)
class RetryPolicy:
    """Bounded retry policy for LLM operations."""

    max_retries: int = 1
    retry_delay_seconds: float = 1.0

    def __post_init__(self) -> None:
        if (
            type(self.max_retries) is not int
            or not 0 <= self.max_retries <= 1
        ):
            raise ValueError("Invalid retry limit.")

        delay = self.retry_delay_seconds

        if (
            type(delay) not in (int, float)
            or not math.isfinite(delay)
            or not 0 < delay <= 10
        ):
            raise ValueError("Invalid retry delay.")

    async def execute(
        self,
        operation: Callable[[], Awaitable[T]],
        *,
        deadline: ExecutionDeadline,
        budget: LLMCallBudget,
        is_retryable: Callable[[Exception], bool],
    ) -> T:
        """Execute an operation within retry and call limits."""

        retries = 0

        while True:
            deadline.ensure_active()
            budget.consume()

            try:
                result = await operation()

            except AgentException:
                raise

            except Exception as error:
                deadline.ensure_active()

                if (
                    retries >= self.max_retries
                    or not is_retryable(error)
                    or budget.remaining_calls <= 0
                ):
                    raise

                if (
                    deadline.remaining_seconds
                    <= self.retry_delay_seconds
                ):
                    raise AgentException(
                        AgentErrorCode.TIMEOUT
                    ) from None

                retries += 1

                await asyncio.sleep(
                    self.retry_delay_seconds
                )

                continue

            deadline.ensure_active()

            return result