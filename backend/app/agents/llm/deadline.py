import math
from dataclasses import dataclass, field
from time import monotonic

from app.schemas.agent_error import AgentErrorCode, AgentException


def _validate_seconds(value: int | float) -> float:
    if type(value) not in (int, float):
        raise ValueError("Invalid timeout value.")

    if not math.isfinite(value) or value <= 0:
        raise ValueError("Timeout must be positive and finite.")

    return float(value)


@dataclass(frozen=True, slots=True)
class ExecutionDeadline:
    """Shared monotonic deadline for an agent execution."""

    timeout_seconds: float

    _expires_at: float = field(
        init=False,
        repr=False,
    )

    def __post_init__(self) -> None:
        timeout = _validate_seconds(self.timeout_seconds)

        object.__setattr__(
            self,
            "timeout_seconds",
            timeout,
        )

        object.__setattr__(
            self,
            "_expires_at",
            monotonic() + timeout,
        )

    @property
    def remaining_seconds(self) -> float:
        return max(
            0.0,
            self._expires_at - monotonic(),
        )

    @property
    def is_expired(self) -> bool:
        return self.remaining_seconds <= 0

    def ensure_active(self) -> None:
        if self.is_expired:
            raise AgentException(
                AgentErrorCode.TIMEOUT
            )

    def invocation_timeout(
        self,
        provider_timeout: int | float,
    ) -> float:
        timeout = _validate_seconds(provider_timeout)

        remaining = self.remaining_seconds

        if remaining <= 0:
            raise AgentException(
                AgentErrorCode.TIMEOUT
            )

        return min(timeout, remaining)