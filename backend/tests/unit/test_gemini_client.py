import asyncio
from unittest.mock import AsyncMock, Mock, patch

import pytest
import httpx

from google.genai.errors import ClientError, ServerError
from langchain_core.messages import (
    AIMessage,
    HumanMessage,
    SystemMessage,
)

from app.agents.llm.gemini_client import GeminiClient
from app.agents.llm.retry_policy import LLMCallBudget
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

CLIENT_PATH = "app.agents.llm.gemini_client"
SLEEP_PATH = "app.agents.llm.retry_policy.asyncio.sleep"


@pytest.fixture
def config():
    settings = Mock()

    settings.agent_deadline_seconds = 90
    settings.gemini_timeout_seconds = 60
    settings.gemini_max_retries = 1
    settings.agent_max_llm_calls = 6

    return settings


@pytest.fixture
def output():
    return AgentOutput(
        response_type=AgentResponseType.GENERAL_RESPONSE,
        message_code=AgentMessageCode.GREETING,
    )


@pytest.fixture
def messages():
    return [
        SystemMessage(content="You are a banking assistant."),
        HumanMessage(content="Hello"),
    ]


@pytest.fixture
def mock_client(output):
    client = Mock()
    runnable = Mock()

    runnable.ainvoke = AsyncMock(
        return_value={
            "raw": AIMessage(content="synthetic-response"),
            "parsed": output,
            "parsing_error": None,
        }
    )

    client.with_structured_output.return_value = runnable

    return client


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


def test_factory_initialization(config):
    with (
        patch(
            f"{CLIENT_PATH}.get_settings",
            return_value=config,
        ),
        patch(
            f"{CLIENT_PATH}.create_gemini_client"
        ) as factory,
    ):
        GeminiClient()

        factory.assert_called_once_with(None)


def test_injected_client_skips_factory(config, mock_client):
    with patch(
        f"{CLIENT_PATH}.create_gemini_client"
    ) as factory:

        GeminiClient(config, client=mock_client)

        factory.assert_not_called()


def test_configuration_forwarded(config):
    with patch(
        f"{CLIENT_PATH}.create_gemini_client"
    ) as factory:

        GeminiClient(config)

        factory.assert_called_once_with(config)


def test_successful_structured_invocation(
    config,
    mock_client,
    messages,
    output,
):
    client = GeminiClient(config, client=mock_client)

    result = asyncio.run(
        client.invoke_structured(messages)
    )

    assert isinstance(result, AgentOutput)
    assert result == output


def test_structured_output_configuration(
    config,
    mock_client,
    messages,
):
    client = GeminiClient(config, client=mock_client)

    asyncio.run(
        client.invoke_structured(messages)
    )

    mock_client.with_structured_output.assert_called_once_with(
        AgentOutput,
        method="json_schema",
        include_raw=True,
    )


def test_messages_forwarded(
    config,
    mock_client,
    messages,
):
    client = GeminiClient(config, client=mock_client)

    asyncio.run(
        client.invoke_structured(messages)
    )

    runnable = mock_client.with_structured_output.return_value

    runnable.ainvoke.assert_awaited_once_with(messages)


def test_tuple_messages_supported(
    config,
    mock_client,
    messages,
    output,
):
    client = GeminiClient(config, client=mock_client)

    result = asyncio.run(
        client.invoke_structured(tuple(messages))
    )

    assert result == output


@pytest.mark.parametrize(
    "invalid_messages",
    [
        [],
        (),
        None,
        "Hello",
        ["Hello"],
        [HumanMessage(content="Hello"), 123],
        {"message": "Hello"},
    ],
)
def test_invalid_messages_rejected(
    config,
    mock_client,
    invalid_messages,
):
    client = GeminiClient(config, client=mock_client)

    with pytest.raises(AgentException) as error:
        asyncio.run(
            client.invoke_structured(invalid_messages)
        )

    assert (
        error.value.code
        == AgentErrorCode.INVALID_REQUEST.value
    )

    mock_client.with_structured_output.assert_not_called()


@pytest.mark.parametrize(
    "invalid_result",
    [
        None,
        [],
        "invalid-response",
        {},
        {"parsed": None, "parsing_error": None},
        {"parsed": {}, "parsing_error": None},
        {"parsed": "invalid", "parsing_error": None},
    ],
)
def test_invalid_provider_response(
    config,
    mock_client,
    messages,
    invalid_result,
):
    runnable = mock_client.with_structured_output.return_value
    runnable.ainvoke.return_value = invalid_result

    client = GeminiClient(config, client=mock_client)

    with pytest.raises(AgentException) as error:
        asyncio.run(
            client.invoke_structured(messages)
        )

    assert (
        error.value.code
        == AgentErrorCode.INVALID_LLM_RESPONSE.value
    )

    runnable.ainvoke.assert_awaited_once()


def test_parsing_error_sanitized(
    config,
    mock_client,
    messages,
    output,
):
    runnable = mock_client.with_structured_output.return_value

    runnable.ainvoke.return_value = {
        "raw": AIMessage(content="synthetic-sensitive-data"),
        "parsed": output,
        "parsing_error": ValueError("synthetic-secret"),
    }

    client = GeminiClient(config, client=mock_client)

    with pytest.raises(AgentException) as error:
        asyncio.run(
            client.invoke_structured(messages)
        )

    assert (
        error.value.code
        == AgentErrorCode.INVALID_LLM_RESPONSE.value
    )

    assert "synthetic-secret" not in str(error.value)
    assert "synthetic-sensitive-data" not in str(error.value)

    runnable.ainvoke.assert_awaited_once()


def test_missing_parsing_error_field(
    config,
    mock_client,
    messages,
    output,
):
    runnable = mock_client.with_structured_output.return_value

    runnable.ainvoke.return_value = {
        "parsed": output,
    }

    client = GeminiClient(config, client=mock_client)

    with pytest.raises(AgentException) as error:
        asyncio.run(
            client.invoke_structured(messages)
        )

    assert (
        error.value.code
        == AgentErrorCode.INVALID_LLM_RESPONSE.value
    )


def test_invalid_constructed_model_rejected(
    config,
    mock_client,
    messages,
):
    invalid_output = AgentOutput.model_construct(
        response_type=AgentResponseType.GENERAL_RESPONSE,
        message_code=AgentMessageCode.CONFIRM_TRANSFER,
    )

    runnable = mock_client.with_structured_output.return_value

    runnable.ainvoke.return_value = {
        "parsed": invalid_output,
        "parsing_error": None,
    }

    client = GeminiClient(config, client=mock_client)

    with pytest.raises(AgentException) as error:
        asyncio.run(
            client.invoke_structured(messages)
        )

    assert (
        error.value.code
        == AgentErrorCode.INVALID_LLM_RESPONSE.value
    )


def test_raw_response_not_returned(
    config,
    mock_client,
    messages,
):
    client = GeminiClient(config, client=mock_client)

    result = asyncio.run(
        client.invoke_structured(messages)
    )

    serialized = result.model_dump_json()

    assert "synthetic-response" not in serialized
    assert "raw" not in result.model_dump()
    assert "parsing_error" not in result.model_dump()


def test_provider_failure_not_retried_when_disabled(
    config,
    mock_client,
    messages,
):
    config.gemini_max_retries = 0

    runnable = mock_client.with_structured_output.return_value

    runnable.ainvoke.side_effect = ConnectionError(
        "synthetic-provider-failure"
    )

    client = GeminiClient(config, client=mock_client)

    with pytest.raises(AgentException) as error:
        asyncio.run(
            client.invoke_structured(messages)
        )

    assert (
        error.value.code
        == AgentErrorCode.LLM_UNAVAILABLE.value
    )

    assert "synthetic-provider-failure" not in str(error.value)

    runnable.ainvoke.assert_awaited_once()


# Retry and error mapping integration tests


def test_create_call_budget(config, mock_client):
    client = GeminiClient(config, client=mock_client)

    budget = client.create_call_budget()

    assert isinstance(budget, LLMCallBudget)
    assert budget.used_calls == 0
    assert budget.remaining_calls == 6


def test_invalid_budget_rejected(
    config,
    mock_client,
    messages,
):
    client = GeminiClient(config, client=mock_client)

    with pytest.raises(AgentException) as error:
        asyncio.run(
            client.invoke_structured(
                messages,
                budget="invalid",
            )
        )

    assert (
        error.value.code
        == AgentErrorCode.INVALID_REQUEST.value
    )

    mock_client.with_structured_output.assert_not_called()


def test_successful_invocation_consumes_budget(
    config,
    mock_client,
    messages,
):
    client = GeminiClient(config, client=mock_client)
    budget = client.create_call_budget()

    asyncio.run(
        client.invoke_structured(
            messages,
            budget=budget,
        )
    )

    assert budget.used_calls == 1
    assert budget.remaining_calls == 5


@pytest.mark.parametrize(
    "status",
    [429, 500, 502, 503, 504],
)
def test_transient_provider_failure_retried(
    config,
    mock_client,
    messages,
    output,
    status,
):
    runnable = mock_client.with_structured_output.return_value

    runnable.ainvoke.side_effect = [
        make_provider_error(status),
        runnable.ainvoke.return_value,
    ]

    client = GeminiClient(config, client=mock_client)
    budget = client.create_call_budget()

    with patch(
        SLEEP_PATH,
        new_callable=AsyncMock,
    ) as sleep:

        result = asyncio.run(
            client.invoke_structured(
                messages,
                budget=budget,
            )
        )

        sleep.assert_awaited_once_with(1.0)

    assert result == output
    assert runnable.ainvoke.await_count == 2
    assert budget.used_calls == 2


@pytest.mark.parametrize(
    "status",
    [400, 401, 403, 404],
)
def test_permanent_provider_failure_not_retried(
    config,
    mock_client,
    messages,
    status,
):
    runnable = mock_client.with_structured_output.return_value

    runnable.ainvoke.side_effect = make_provider_error(status)

    client = GeminiClient(config, client=mock_client)
    budget = client.create_call_budget()

    with patch(
        SLEEP_PATH,
        new_callable=AsyncMock,
    ) as sleep:

        with pytest.raises(AgentException) as error:
            asyncio.run(
                client.invoke_structured(
                    messages,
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
def test_retry_exhaustion_maps_provider_error(
    config,
    mock_client,
    messages,
    status,
    expected_code,
):
    runnable = mock_client.with_structured_output.return_value

    runnable.ainvoke.side_effect = make_provider_error(status)

    client = GeminiClient(config, client=mock_client)
    budget = client.create_call_budget()

    with patch(
        SLEEP_PATH,
        new_callable=AsyncMock,
    ):
        with pytest.raises(AgentException) as error:
            asyncio.run(
                client.invoke_structured(
                    messages,
                    budget=budget,
                )
            )

    assert error.value.code == expected_code.value
    assert "synthetic-sensitive-error" not in str(error.value)
    assert runnable.ainvoke.await_count == 2
    assert budget.used_calls == 2


def test_connection_failure_retried(
    config,
    mock_client,
    messages,
    output,
):
    runnable = mock_client.with_structured_output.return_value

    runnable.ainvoke.side_effect = [
        ConnectionError("temporary failure"),
        runnable.ainvoke.return_value,
    ]

    client = GeminiClient(config, client=mock_client)

    with patch(
        SLEEP_PATH,
        new_callable=AsyncMock,
    ):
        result = asyncio.run(
            client.invoke_structured(messages)
        )

    assert result == output
    assert runnable.ainvoke.await_count == 2


def test_unexpected_error_sanitized(
    config,
    mock_client,
    messages,
):
    runnable = mock_client.with_structured_output.return_value

    runnable.ainvoke.side_effect = RuntimeError(
        "synthetic-internal-secret"
    )

    client = GeminiClient(config, client=mock_client)

    with pytest.raises(AgentException) as error:
        asyncio.run(
            client.invoke_structured(messages)
        )

    assert (
        error.value.code
        == AgentErrorCode.INTERNAL_ERROR.value
    )

    assert "synthetic-internal-secret" not in str(error.value)

    runnable.ainvoke.assert_awaited_once()


def test_structured_client_initialization_failure(
    config,
    mock_client,
    messages,
):
    mock_client.with_structured_output.side_effect = (
        RuntimeError("synthetic-initialization-secret")
    )

    client = GeminiClient(config, client=mock_client)
    budget = client.create_call_budget()

    with pytest.raises(AgentException) as error:
        asyncio.run(
            client.invoke_structured(
                messages,
                budget=budget,
            )
        )

    assert (
        error.value.code
        == AgentErrorCode.INTERNAL_ERROR.value
    )

    assert budget.used_calls == 0

    assert (
        "synthetic-initialization-secret"
        not in str(error.value)
    )


def test_exhausted_budget_prevents_provider_call(
    config,
    mock_client,
    messages,
):
    client = GeminiClient(config, client=mock_client)

    budget = LLMCallBudget(1)
    budget.consume()

    with pytest.raises(AgentException) as error:
        asyncio.run(
            client.invoke_structured(
                messages,
                budget=budget,
            )
        )

    assert (
        error.value.code
        == AgentErrorCode.RATE_LIMIT_EXCEEDED.value
    )

    mock_client.with_structured_output.assert_not_called()


def test_retry_prevented_when_budget_exhausted(
    config,
    mock_client,
    messages,
):
    runnable = mock_client.with_structured_output.return_value

    runnable.ainvoke.side_effect = make_provider_error(503)

    client = GeminiClient(config, client=mock_client)
    budget = LLMCallBudget(1)

    with patch(
        SLEEP_PATH,
        new_callable=AsyncMock,
    ) as sleep:

        with pytest.raises(AgentException) as error:
            asyncio.run(
                client.invoke_structured(
                    messages,
                    budget=budget,
                )
            )

        sleep.assert_not_awaited()

    assert (
        error.value.code
        == AgentErrorCode.LLM_UNAVAILABLE.value
    )

    assert budget.remaining_calls == 0

    runnable.ainvoke.assert_awaited_once()


def test_shared_call_budget_across_invocations(
    config,
    mock_client,
    messages,
):
    client = GeminiClient(config, client=mock_client)

    deadline = client.create_deadline()
    budget = LLMCallBudget(2)

    async def scenario():
        for _ in range(2):
            await client.invoke_structured(
                messages,
                deadline=deadline,
                budget=budget,
            )

        with pytest.raises(AgentException) as error:
            await client.invoke_structured(
                messages,
                deadline=deadline,
                budget=budget,
            )

        assert (
            error.value.code
            == AgentErrorCode.RATE_LIMIT_EXCEEDED.value
        )

    asyncio.run(scenario())

    runnable = mock_client.with_structured_output.return_value

    assert runnable.ainvoke.await_count == 2
    assert budget.used_calls == 2


def test_existing_agent_exception_preserved(
    config,
    mock_client,
    messages,
):
    original_error = AgentException(
        AgentErrorCode.INVALID_LLM_RESPONSE
    )

    runnable = mock_client.with_structured_output.return_value
    runnable.ainvoke.side_effect = original_error

    client = GeminiClient(config, client=mock_client)

    with pytest.raises(AgentException) as error:
        asyncio.run(
            client.invoke_structured(messages)
        )

    assert error.value is original_error

    runnable.ainvoke.assert_awaited_once()


def test_external_cancellation_preserved(
    config,
    mock_client,
    messages,
):
    runnable = mock_client.with_structured_output.return_value

    runnable.ainvoke.side_effect = asyncio.CancelledError()

    client = GeminiClient(config, client=mock_client)

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(
            client.invoke_structured(messages)
        )

    runnable.ainvoke.assert_awaited_once()

@pytest.mark.parametrize("status, expected_code", [
    (429, AgentErrorCode.RATE_LIMIT_EXCEEDED),
    (503, AgentErrorCode.LLM_UNAVAILABLE),
])
@pytest.mark.parametrize("hint", ["30", "invalid"])
def test_provider_retry_hint_blocks_retry(config, mock_client, messages, status, expected_code, hint):
    error = make_provider_error(status)
    error.response = httpx.Response(status, headers={"Retry-After": hint})
    runnable = mock_client.with_structured_output.return_value
    runnable.ainvoke.side_effect = error
    client = GeminiClient(config, client=mock_client)
    budget = client.create_call_budget()
    with patch(SLEEP_PATH, new_callable=AsyncMock) as sleep:
        with pytest.raises(AgentException) as caught:
            asyncio.run(client.invoke_structured(messages, budget=budget))
        sleep.assert_not_awaited()
    assert caught.value.code == expected_code.value
    assert budget.used_calls == 1
    runnable.ainvoke.assert_awaited_once()


@pytest.mark.parametrize("hint", ["0", "1"])
def test_short_provider_retry_hint_allows_retry(config, mock_client, messages, output, hint):
    error = make_provider_error(429)
    error.response = httpx.Response(429, headers={"Retry-After": hint})
    runnable = mock_client.with_structured_output.return_value
    runnable.ainvoke.side_effect = [error, runnable.ainvoke.return_value]
    client = GeminiClient(config, client=mock_client)
    budget = client.create_call_budget()
    with patch(SLEEP_PATH, new_callable=AsyncMock) as sleep:
        result = asyncio.run(client.invoke_structured(messages, budget=budget))
        sleep.assert_awaited_once_with(1.0)
    assert result == output
    assert budget.used_calls == 2
    assert runnable.ainvoke.await_count == 2
