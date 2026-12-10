import asyncio
from unittest.mock import AsyncMock, Mock, patch

import pytest

from langchain_core.messages import (
    AIMessage,
    HumanMessage,
    SystemMessage,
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

CLIENT_PATH = "app.agents.llm.gemini_client"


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


def test_factory_initialization():
    with patch(
        f"{CLIENT_PATH}.create_gemini_client"
    ) as factory:

        GeminiClient()

        factory.assert_called_once_with(None)


def test_injected_client_skips_factory(mock_client):
    with patch(
        f"{CLIENT_PATH}.create_gemini_client"
    ) as factory:

        GeminiClient(client=mock_client)

        factory.assert_not_called()


def test_configuration_forwarded():
    config = Mock()

    with patch(
        f"{CLIENT_PATH}.create_gemini_client"
    ) as factory:

        GeminiClient(config)

        factory.assert_called_once_with(config)


def test_successful_structured_invocation(
    mock_client,
    messages,
    output,
):
    client = GeminiClient(client=mock_client)

    result = asyncio.run(
        client.invoke_structured(messages)
    )

    assert isinstance(result, AgentOutput)
    assert result == output


def test_structured_output_configuration(
    mock_client,
    messages,
):
    client = GeminiClient(client=mock_client)

    asyncio.run(
        client.invoke_structured(messages)
    )

    mock_client.with_structured_output.assert_called_once_with(
        AgentOutput,
        method="json_schema",
        include_raw=True,
    )


def test_messages_forwarded(mock_client, messages):
    client = GeminiClient(client=mock_client)

    asyncio.run(
        client.invoke_structured(messages)
    )

    runnable = mock_client.with_structured_output.return_value

    runnable.ainvoke.assert_awaited_once_with(messages)


def test_tuple_messages_supported(
    mock_client,
    messages,
    output,
):
    client = GeminiClient(client=mock_client)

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
    mock_client,
    invalid_messages,
):
    client = GeminiClient(client=mock_client)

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
    mock_client,
    messages,
    invalid_result,
):
    runnable = mock_client.with_structured_output.return_value
    runnable.ainvoke.return_value = invalid_result

    client = GeminiClient(client=mock_client)

    with pytest.raises(AgentException) as error:
        asyncio.run(
            client.invoke_structured(messages)
        )

    assert (
        error.value.code
        == AgentErrorCode.INVALID_LLM_RESPONSE.value
    )


def test_parsing_error_sanitized(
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

    client = GeminiClient(client=mock_client)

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


def test_missing_parsing_error_field(
    mock_client,
    messages,
    output,
):
    runnable = mock_client.with_structured_output.return_value

    runnable.ainvoke.return_value = {
        "parsed": output,
    }

    client = GeminiClient(client=mock_client)

    with pytest.raises(AgentException) as error:
        asyncio.run(
            client.invoke_structured(messages)
        )

    assert (
        error.value.code
        == AgentErrorCode.INVALID_LLM_RESPONSE.value
    )


def test_invalid_constructed_model_rejected(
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

    client = GeminiClient(client=mock_client)

    with pytest.raises(AgentException) as error:
        asyncio.run(
            client.invoke_structured(messages)
        )

    assert (
        error.value.code
        == AgentErrorCode.INVALID_LLM_RESPONSE.value
    )


def test_raw_response_not_returned(
    mock_client,
    messages,
):
    client = GeminiClient(client=mock_client)

    result = asyncio.run(
        client.invoke_structured(messages)
    )

    serialized = result.model_dump_json()

    assert "synthetic-response" not in serialized
    assert "raw" not in result.model_dump()
    assert "parsing_error" not in result.model_dump()


def test_provider_failure_not_retried(
    mock_client,
    messages,
):
    runnable = mock_client.with_structured_output.return_value

    runnable.ainvoke.side_effect = ConnectionError(
        "synthetic-provider-failure"
    )

    client = GeminiClient(client=mock_client)

    with pytest.raises(ConnectionError):
        asyncio.run(
            client.invoke_structured(messages)
        )

    runnable.ainvoke.assert_awaited_once()