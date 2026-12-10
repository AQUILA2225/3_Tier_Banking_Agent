from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

import httpx
from google.genai.errors import APIError
from langchain_google_genai.chat_models import (
    ChatGoogleGenerativeAIError,
    GoogleAuthenticationError,
    GoogleContextOverflowError,
    GoogleInvalidRequestError,
    GoogleModelNotFoundError,
    GooglePermissionDeniedError,
    GoogleRateLimitError,
)

from app.agents.llm.retry_policy import is_retryable_status
from app.schemas.agent_error import AgentErrorCode, AgentException


WRAPPED_CLIENT_STATUSES = (
    (GoogleInvalidRequestError, 400),
    (GoogleAuthenticationError, 401),
    (GooglePermissionDeniedError, 403),
    (GoogleModelNotFoundError, 404),
    (GoogleRateLimitError, 429),
)

# GeminiClient uses RetryPolicy's default one-second delay.
MAX_PROVIDER_RETRY_DELAY_SECONDS = 1.0


def get_provider_status(error: Exception) -> int | None:
    if isinstance(error, APIError):
        status = error.code
    elif isinstance(error, httpx.HTTPStatusError):
        status = error.response.status_code
    elif isinstance(error, ChatGoogleGenerativeAIError):
        cause = error.__cause__
        if isinstance(cause, APIError):
            status = cause.code
        else:
            status = None
            for error_type, status_code in WRAPPED_CLIENT_STATUSES:
                if isinstance(error, error_type):
                    status = status_code
                    break
    else:
        return None
    if type(status) is int and 100 <= status <= 599:
        return status
    return None


def provider_allows_retry(error: Exception) -> bool:
    """Reject invalid hints or waits exceeding the client's fixed delay."""
    if isinstance(error, (APIError, httpx.HTTPStatusError)):
        response = error.response
    elif isinstance(error, ChatGoogleGenerativeAIError) and isinstance(
        error.__cause__, APIError
    ):
        response = error.__cause__.response
    else:
        return True

    if response is None:
        return True

    try:
        headers = response.headers
        raw = headers.get("Retry-After")
        if raw is None:
            return True
        if not isinstance(raw, str):
            return False
        value = raw.strip()
        if not value or len(value) > 128:
            return False
        if value.isascii() and value.isdecimal():
            return int(value) <= MAX_PROVIDER_RETRY_DELAY_SECONDS
        retry_at = parsedate_to_datetime(value)
        if retry_at.tzinfo is None:
            return False
        delay = (retry_at - datetime.now(timezone.utc)).total_seconds()
        return delay <= MAX_PROVIDER_RETRY_DELAY_SECONDS
    except (AttributeError, TypeError, ValueError, OverflowError, IndexError):
        return False


def is_retryable_provider_error(error: Exception) -> bool:
    if isinstance(error, (AgentException, GoogleContextOverflowError)):
        return False
    if isinstance(error, (ConnectionError, httpx.NetworkError, httpx.TimeoutException)):
        return True
    return is_retryable_status(get_provider_status(error)) and provider_allows_retry(error)


def map_provider_error(error: Exception) -> AgentException:
    if isinstance(error, AgentException):
        return error
    if isinstance(error, GoogleContextOverflowError):
        return AgentException(AgentErrorCode.LLM_UNAVAILABLE)
    if isinstance(error, (TimeoutError, httpx.TimeoutException)):
        return AgentException(AgentErrorCode.TIMEOUT)
    if isinstance(error, (ConnectionError, httpx.NetworkError)):
        return AgentException(AgentErrorCode.LLM_UNAVAILABLE)
    status = get_provider_status(error)
    if status == 429:
        return AgentException(AgentErrorCode.RATE_LIMIT_EXCEEDED)
    if status == 504:
        return AgentException(AgentErrorCode.TIMEOUT)
    if isinstance(error, (APIError, httpx.HTTPStatusError, ChatGoogleGenerativeAIError)):
        return AgentException(AgentErrorCode.LLM_UNAVAILABLE)
    return AgentException(AgentErrorCode.INTERNAL_ERROR)
