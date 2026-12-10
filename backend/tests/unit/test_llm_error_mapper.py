import httpx
import pytest

from google.genai.errors import ClientError, ServerError

from app.agents.llm.error_mapper import (
    get_provider_status,
    is_retryable_provider_error,
    map_provider_error,
)
from app.schemas.agent_error import (
    AgentErrorCode,
    AgentException,
)


pytestmark = pytest.mark.unit


def make_provider_error(status):
    error_class = (
        ClientError if status < 500 else ServerError
    )

    return error_class(
        status,
        {
            "error": {
                "code": status,
                "message": "synthetic-sensitive-error",
            }
        },
    )


def make_http_error(status):
    request = httpx.Request(
        "POST",
        "https://example.invalid",
    )

    response = httpx.Response(
        status,
        request=request,
    )

    return httpx.HTTPStatusError(
        "synthetic-sensitive-error",
        request=request,
        response=response,
    )


@pytest.mark.parametrize(
    "status",
    [400, 401, 403, 404, 429, 500, 502, 503, 504],
)
def test_google_provider_status(status):
    error = make_provider_error(status)

    assert get_provider_status(error) == status


@pytest.mark.parametrize(
    "status",
    [400, 429, 503, 504],
)
def test_http_provider_status(status):
    error = make_http_error(status)

    assert get_provider_status(error) == status


def test_unknown_exception_has_no_status():
    assert get_provider_status(
        RuntimeError("unknown")
    ) is None


def test_untrusted_status_attribute_ignored():
    error = RuntimeError("unknown")
    error.code = 429

    assert get_provider_status(error) is None


@pytest.mark.parametrize(
    "status",
    [429, 500, 502, 503, 504],
)
def test_retryable_provider_errors(status):
    assert is_retryable_provider_error(
        make_provider_error(status)
    ) is True


@pytest.mark.parametrize(
    "status",
    [400, 401, 403, 404, 422],
)
def test_non_retryable_provider_errors(status):
    assert is_retryable_provider_error(
        make_provider_error(status)
    ) is False


@pytest.mark.parametrize(
    "error",
    [
        ConnectionError("connection failure"),
        httpx.ConnectError("connection failure"),
        httpx.ReadError("network failure"),
        httpx.ReadTimeout("timeout"),
    ],
)
def test_retryable_network_errors(error):
    assert is_retryable_provider_error(error) is True


@pytest.mark.parametrize(
    "error",
    [
        ValueError("invalid"),
        RuntimeError("unexpected"),
        TimeoutError("local timeout"),
        AgentException(AgentErrorCode.TIMEOUT),
        AgentException(
            AgentErrorCode.INVALID_LLM_RESPONSE
        ),
    ],
)
def test_non_retryable_internal_errors(error):
    assert is_retryable_provider_error(error) is False


@pytest.mark.parametrize(
    "status, expected_code, expected_status",
    [
        (400, AgentErrorCode.LLM_UNAVAILABLE, 503),
        (401, AgentErrorCode.LLM_UNAVAILABLE, 503),
        (403, AgentErrorCode.LLM_UNAVAILABLE, 503),
        (404, AgentErrorCode.LLM_UNAVAILABLE, 503),
        (429, AgentErrorCode.RATE_LIMIT_EXCEEDED, 429),
        (500, AgentErrorCode.LLM_UNAVAILABLE, 503),
        (502, AgentErrorCode.LLM_UNAVAILABLE, 503),
        (503, AgentErrorCode.LLM_UNAVAILABLE, 503),
        (504, AgentErrorCode.TIMEOUT, 504),
    ],
)
def test_provider_error_mapping(
    status,
    expected_code,
    expected_status,
):
    mapped = map_provider_error(
        make_provider_error(status)
    )

    assert mapped.code == expected_code.value
    assert mapped.status_code == expected_status


@pytest.mark.parametrize(
    "error, expected_code",
    [
        (
            ConnectionError("secret"),
            AgentErrorCode.LLM_UNAVAILABLE,
        ),
        (
            httpx.ConnectError("secret"),
            AgentErrorCode.LLM_UNAVAILABLE,
        ),
        (
            httpx.ReadTimeout("secret"),
            AgentErrorCode.TIMEOUT,
        ),
        (
            TimeoutError("secret"),
            AgentErrorCode.TIMEOUT,
        ),
        (
            RuntimeError("secret"),
            AgentErrorCode.INTERNAL_ERROR,
        ),
        (
            ValueError("secret"),
            AgentErrorCode.INTERNAL_ERROR,
        ),
    ],
)
def test_exception_mapping(error, expected_code):
    mapped = map_provider_error(error)

    assert mapped.code == expected_code.value
    assert "secret" not in str(mapped)


def test_existing_agent_exception_preserved():
    error = AgentException(
        AgentErrorCode.INVALID_REQUEST
    )

    assert map_provider_error(error) is error


def test_provider_error_message_sanitized():
    mapped = map_provider_error(
        make_provider_error(503)
    )

    assert "synthetic-sensitive-error" not in str(mapped)


def test_http_error_message_sanitized():
    mapped = map_provider_error(
        make_http_error(429)
    )

    assert "synthetic-sensitive-error" not in str(mapped)
    assert "example.invalid" not in str(mapped)