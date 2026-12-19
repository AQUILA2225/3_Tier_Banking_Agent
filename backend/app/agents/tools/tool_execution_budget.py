"""Request-local admission budget and sequential banking tool execution.

The trusted orchestrator creates exactly one instance per agent request and
uses it for every model-proposed tool call. Keep the attempt scope open until
all validation, auditing, dispatch, result handling and cleanup have finished.
"""
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from threading import Lock

from app.agents.tools.tool_authorization import ToolAuthorization
from app.guardrails.config import DEFAULT_GUARDRAIL_CONFIG, GuardrailConfig
from app.schemas.agent_context import AgentExecutionContext
from app.schemas.agent_error import AgentErrorCode, AgentException


@dataclass(frozen=True, slots=True)
class ToolAttempt:
    """Backend-generated reservation metadata; not an authorization token."""

    completed_calls: int

    @property
    def attempt_number(self) -> int:
        return self.completed_calls + 1


@dataclass(frozen=True, slots=True)
class ToolBudgetSnapshot:
    used_calls: int
    max_calls: int
    active: bool

    @property
    def remaining_calls(self) -> int:
        return self.max_calls - self.used_calls


class ToolExecutionBudget:
    """One non-reentrant execution gate, bound to one trusted authorization.

    check_deadline is a trusted zero-argument adapter to the request's
    existing ExecutionDeadline. It returns None if time remains and raises
    AgentException(TIMEOUT) otherwise. Never create a new deadline per tool.

    The same GuardrailConfig must be used by the audited GuardrailService.
    Attempts admitted to the gate consume budget before proposal evaluation,
    even if the proposal is rejected or service execution later fails.
    """

    __slots__ = (
        "_authorization", "_check_deadline", "_max_calls",
        "_used_calls", "_active", "_state_lock",
    )

    def __init__(
        self,
        *,
        authorization: ToolAuthorization,
        check_deadline: Callable[[], None],
        config: GuardrailConfig = DEFAULT_GUARDRAIL_CONFIG,
    ) -> None:
        if type(authorization) is not ToolAuthorization:
            raise AgentException(AgentErrorCode.ACCESS_DENIED)
        authorization.validate_context(authorization.context)

        if not isinstance(config, GuardrailConfig) or not callable(check_deadline):
            raise AgentException(AgentErrorCode.INTERNAL_ERROR)

        limit = config.max_tool_calls
        if type(limit) is not int or limit <= 0:
            raise AgentException(AgentErrorCode.INTERNAL_ERROR)

        self._authorization = authorization
        self._check_deadline = check_deadline
        self._max_calls = limit
        self._used_calls = 0
        self._active = False
        self._state_lock = Lock()

    @property
    def max_calls(self) -> int:
        return self._max_calls

    def snapshot(self) -> ToolBudgetSnapshot:
        with self._state_lock:
            return ToolBudgetSnapshot(
                used_calls=self._used_calls,
                max_calls=self._max_calls,
                active=self._active,
            )

    @property
    def used_calls(self) -> int:
        return self.snapshot().used_calls

    @property
    def remaining_calls(self) -> int:
        return self.snapshot().remaining_calls

    def ensure_deadline(self) -> None:
        """Recheck the same request deadline, including before dispatch."""
        try:
            if self._check_deadline() is not None:
                raise AgentException(AgentErrorCode.INTERNAL_ERROR)
        except AgentException:
            raise
        except Exception:
            raise AgentException(AgentErrorCode.INTERNAL_ERROR) from None

    @contextmanager
    def attempt(self, *, context: AgentExecutionContext) -> Iterator[ToolAttempt]:
        """Acquire exclusive execution ownership and reserve one attempt.

        A busy/reentrant call, invalid context, expired deadline or exhausted
        budget cannot obtain a reservation. The executor must audit such
        denials separately using verified request metadata (Step 9.7.6).
        A proposal rejected after admission is never refunded.

        No state mutex is held while invoking downstream code or awaiting
        operations. The active flag remains set for the entire scope.
        """
        self._authorization.validate_context(context)

        with self._state_lock:
            if self._active:
                raise AgentException(AgentErrorCode.CONVERSATION_BUSY)
            self._active = True

        try:
            self.ensure_deadline()

            with self._state_lock:
                if self._used_calls >= self._max_calls:
                    raise AgentException(AgentErrorCode.RATE_LIMIT_EXCEEDED)
                previous_count = self._used_calls
                self._used_calls += 1

            yield ToolAttempt(completed_calls=previous_count)
        finally:
            # Even a BaseException or cancellation releases the gate when
            # the actual downstream operation has finished/unwound.
            with self._state_lock:
                self._active = False
