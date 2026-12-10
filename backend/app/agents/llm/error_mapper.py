import httpx

from google.genai.errors import APIError

from app.agents.llm.retry_policy import is_retryable_status
from app.schemas.agent_error import (
    AgentErrorCode,
    AgentException,
)


def get_provider_status(error: Exception) -> int | None:
    """Extract a status code from a recognized provider error."""

    if isinstance(error, APIError):
        status = error.code

    elif isinstance(error, httpx.HTTPStatusError):
        status = error.response.status_code

    else:
        return None

    if type(status) is int and 100 <= status <= 599:
        return status

    return None


def is_retryable_provider_error(error: Exception) -> bool:
    """Determine whether a provider failure is transient."""

    if isinstance(error, AgentException):
        return False

    if isinstance(
        error,
        (
            ConnectionError,
            httpx.NetworkError,
            httpx.TimeoutException,
        ),
    ):
        return True

    status = get_provider_status(error)

    return is_retryable_status(status)


def map_provider_error(error: Exception) -> AgentException:
    """Convert provider failures into safe application errors."""

    if isinstance(error, AgentException):
        return error

    if isinstance(
        error,
        (
            TimeoutError,
            httpx.TimeoutException,
        ),
    ):
        return AgentException(
            AgentErrorCode.TIMEOUT
        )

    if isinstance(
        error,
        (
            ConnectionError,
            httpx.NetworkError,
        ),
    ):
        return AgentException(
            AgentErrorCode.LLM_UNAVAILABLE
        )

    status = get_provider_status(error)

    if status == 429:
        return AgentException(
            AgentErrorCode.RATE_LIMIT_EXCEEDED
        )

    if status == 504:
        return AgentException(
            AgentErrorCode.TIMEOUT
        )

    if isinstance(
        error,
        (
            APIError,
            httpx.HTTPStatusError,
        ),
    ):
        return AgentException(
            AgentErrorCode.LLM_UNAVAILABLE
        )

    return AgentException(
        AgentErrorCode.INTERNAL_ERROR
    )