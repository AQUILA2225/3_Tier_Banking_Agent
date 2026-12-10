import asyncio
from unittest.mock import AsyncMock, Mock, patch

import httpx
import pytest

from google.genai.errors import APIError, ClientError, ServerError
from langchain_core.messages import HumanMessage
from langchain_google_genai.chat_models import (
    ChatGoogleGenerativeAIError,
    GoogleAPIError,
    GoogleAuthenticationError,
    GoogleContextOverflowError,
    GoogleInvalidRequestError,
    GoogleModelNotFoundError,
    GooglePermissionDeniedError,
    GoogleRateLimitError,
    _handle_client_error,
    _handle_server_error,
)

from app.agents.llm.error_mapper import (
    get_provider_status,
    is_retryable_provider_error,
    map_provider_error,
)
from app.agents.llm.gemini_client import GeminiClient
from app.schemas.agent_error import (
    AgentErrorCode,
    AgentException,
)
from app.schemas.agent_output import (
    AgentMessageCode,
    AgentOutput,
    AgentResponseType,
)


pytestmark = pytest.mark.unit

SLEEP_PATH = "app.agents.llm.retry_policy.asyncio.sleep"


def make_provider_error(
    status,
    message="synthetic-sensitive-error",
):
    error_class = (
        ClientError if status < 500 else ServerError
    )

    return error_class(
        status,
        {
            "error": {
                "code": status,
                "message": message,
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


def make_wrapped_error(
    status,
    message="synthetic-sensitive-error",
):
    original = make_provider_error(
        status,
        message,
    )

    try:
        if isinstance(original, ClientError):
            _handle_client_error(
                original,
                {"model": "synthetic-model"},
            )
        else:
            _handle_server_error(original)

    except Exception as error:
        return error

    raise AssertionError(
        "Provider handler did not raise an exception."
    )


@pytest.mark.parametrize(
    "status",
    [400, 401, 403, 404, 429, 500, 502, 503, 504],
)
def test_google_provider_status(status):
    assert get_provider_status(
        make_provider_error(status)
    ) == status


@pytest.mark.parametrize(
    "status",
    [400, 429, 503, 504],
)
def test_http_provider_status(status):
    assert get_provider_status(
        make_http_error(status)
    ) == status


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


# Actual LangChain exception classification tests


@pytest.mark.parametrize(
    "status, expected_type",
    [
        (400, GoogleInvalidRequestError),
        (401, GoogleAuthenticationError),
        (403, GooglePermissionDeniedError),
        (404, GoogleModelNotFoundError),
        (429, GoogleRateLimitError),
        (422, ChatGoogleGenerativeAIError),
        (500, GoogleAPIError),
        (502, GoogleAPIError),
        (503, GoogleAPIError),
        (504, GoogleAPIError),
    ],
)
def test_actual_langchain_exception_type(
    status,
    expected_type,
):
    error = make_wrapped_error(status)

    assert isinstance(error, expected_type)
    assert isinstance(error.__cause__, APIError)
    assert get_provider_status(error) == status


@pytest.mark.parametrize(
    "status",
    [429, 500, 502, 503, 504],
)
def test_wrapped_transient_errors_retryable(status):
    error = make_wrapped_error(status)

    assert is_retryable_provider_error(error) is True


@pytest.mark.parametrize(
    "status",
    [400, 401, 403, 404, 422],
)
def test_wrapped_permanent_errors_not_retryable(status):
    error = make_wrapped_error(status)

    assert is_retryable_provider_error(error) is False


@pytest.mark.parametrize(
    "status, expected_code, expected_status",
    [
        (400, AgentErrorCode.LLM_UNAVAILABLE, 503),
        (401, AgentErrorCode.LLM_UNAVAILABLE, 503),
        (403, AgentErrorCode.LLM_UNAVAILABLE, 503),
        (404, AgentErrorCode.LLM_UNAVAILABLE, 503),
        (422, AgentErrorCode.LLM_UNAVAILABLE, 503),
        (429, AgentErrorCode.RATE_LIMIT_EXCEEDED, 429),
        (500, AgentErrorCode.LLM_UNAVAILABLE, 503),
        (502, AgentErrorCode.LLM_UNAVAILABLE, 503),
        (503, AgentErrorCode.LLM_UNAVAILABLE, 503),
        (504, AgentErrorCode.TIMEOUT, 504),
    ],
)
def test_wrapped_provider_error_mapping(
    status,
    expected_code,
    expected_status,
):
    error = make_wrapped_error(status)

    mapped = map_provider_error(error)

    assert mapped.code == expected_code.value
    assert mapped.status_code == expected_status
    assert "synthetic-sensitive-error" not in str(mapped)
    assert "synthetic-model" not in str(mapped)


@pytest.mark.parametrize(
    "error_type, expected_status",
    [
        (GoogleInvalidRequestError, 400),
        (GoogleAuthenticationError, 401),
        (GooglePermissionDeniedError, 403),
        (GoogleModelNotFoundError, 404),
        (GoogleRateLimitError, 429),
    ],
)
def test_wrapped_error_without_original_cause(
    error_type,
    expected_status,
):
    error = error_type("synthetic-secret")

    assert error.__cause__ is None

    assert get_provider_status(error) == expected_status


def test_generic_wrapper_without_cause():
    error = ChatGoogleGenerativeAIError(
        "synthetic-secret"
    )

    assert get_provider_status(error) is None

    assert is_retryable_provider_error(error) is False

    mapped = map_provider_error(error)

    assert (
        mapped.code
        == AgentErrorCode.LLM_UNAVAILABLE.value
    )

    assert "synthetic-secret" not in str(mapped)


def test_unrecognized_exception_cause_ignored():
    error = RuntimeError("unexpected error")

    error.__cause__ = make_provider_error(429)

    assert get_provider_status(error) is None
    assert is_retryable_provider_error(error) is False

    mapped = map_provider_error(error)

    assert (
        mapped.code
        == AgentErrorCode.INTERNAL_ERROR.value
    )


def test_context_overflow_not_retried():
    error = make_wrapped_error(
        400,
        "Input exceeds the maximum number of tokens allowed",
    )

    assert isinstance(
        error,
        GoogleContextOverflowError,
    )

    assert is_retryable_provider_error(error) is False

    mapped = map_provider_error(error)

    assert (
        mapped.code
        == AgentErrorCode.LLM_UNAVAILABLE.value
    )


# Gemini client integration with actual wrapper classes


@pytest.fixture
def client_config():
    config = Mock()

    config.agent_deadline_seconds = 90
    config.gemini_timeout_seconds = 60
    config.gemini_max_retries = 1
    config.agent_max_llm_calls = 6

    return config


@pytest.fixture
def mock_provider():
    provider = Mock()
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

    provider.with_structured_output.return_value = runnable

    return provider


@pytest.mark.parametrize(
    "status",
    [429, 500, 502, 503, 504],
)
def test_client_retries_wrapped_provider_error(
    status,
    client_config,
    mock_provider,
):
    runnable = mock_provider.with_structured_output.return_value

    runnable.ainvoke.side_effect = [
        make_wrapped_error(status),
        runnable.ainvoke.return_value,
    ]

    client = GeminiClient(
        client_config,
        client=mock_provider,
    )

    budget = client.create_call_budget()

    with patch(
        SLEEP_PATH,
        new_callable=AsyncMock,
    ) as sleep:

        result = asyncio.run(
            client.invoke_structured(
                [HumanMessage(content="Hello")],
                budget=budget,
            )
        )

        sleep.assert_awaited_once_with(1.0)

    assert isinstance(result, AgentOutput)
    assert runnable.ainvoke.await_count == 2
    assert budget.used_calls == 2


@pytest.mark.parametrize(
    "status",
    [400, 401, 403, 404, 422],
)
def test_client_does_not_retry_permanent_wrapped_error(
    status,
    client_config,
    mock_provider,
):
    runnable = mock_provider.with_structured_output.return_value

    runnable.ainvoke.side_effect = make_wrapped_error(
        status
    )

    client = GeminiClient(
        client_config,
        client=mock_provider,
    )

    budget = client.create_call_budget()

    with patch(
        SLEEP_PATH,
        new_callable=AsyncMock,
    ) as sleep:

        with pytest.raises(AgentException) as error:
            asyncio.run(
                client.invoke_structured(
                    [HumanMessage(content="Hello")],
                    budget=budget,
                )
            )

        sleep.assert_not_awaited()

    assert (
        error.value.code
        == AgentErrorCode.LLM_UNAVAILABLE.value
    )

    assert budget.used_calls == 1

    runnable.ainvoke.assert_awaited_once()


@pytest.mark.parametrize(
    "status, expected_code",
    [
        (429, AgentErrorCode.RATE_LIMIT_EXCEEDED),
        (503, AgentErrorCode.LLM_UNAVAILABLE),
        (504, AgentErrorCode.TIMEOUT),
    ],
)
def test_client_wrapped_error_retry_exhaustion(
    status,
    expected_code,
    client_config,
    mock_provider,
):
    runnable = mock_provider.with_structured_output.return_value

    runnable.ainvoke.side_effect = make_wrapped_error(
        status
    )

    client = GeminiClient(
        client_config,
        client=mock_provider,
    )

    budget = client.create_call_budget()

    with patch(
        SLEEP_PATH,
        new_callable=AsyncMock,
    ):
        with pytest.raises(AgentException) as error:
            asyncio.run(
                client.invoke_structured(
                    [HumanMessage(content="Hello")],
                    budget=budget,
                )
            )

    assert error.value.code == expected_code.value
    assert "synthetic-sensitive-error" not in str(error.value)
    assert runnable.ainvoke.await_count == 2
    assert budget.used_calls == 2
