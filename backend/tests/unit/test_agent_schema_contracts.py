from datetime import datetime, timezone
from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.core.config import Settings
from app.guardrails.config import DEFAULT_GUARDRAIL_CONFIG
from app.schemas.agent_chat import ChatRequest, ChatResponse
from app.schemas.agent_conversation import (
    ConversationMessageResponse,
    MessageRole,
)
from app.schemas.agent_context import AgentExecutionContext
from app.schemas.agent_tool import AgentToolName
from app.schemas.agent_output import (
    AgentResponseType,
    AgentMessageCode,
)
from app.schemas.agent_error import (
    AgentErrorCode,
    AgentException,
    ERROR_SPECS,
    build_agent_error,
)

pytestmark = pytest.mark.unit


@pytest.fixture
def agent_settings(monkeypatch):
    for name in Settings.model_fields:
        monkeypatch.delenv(name.upper(), raising=False)
        monkeypatch.delenv(name.lower(), raising=False)

    return Settings(
        _env_file=None,
        db_password="synthetic",
        jwt_secret_key="a" * 64,
    )


def test_input_limit_consistency(agent_settings):
    limit = agent_settings.agent_max_input_length

    assert limit == DEFAULT_GUARDRAIL_CONFIG.max_input_length

    request = ChatRequest(message="a" * limit)

    assert len(request.message) == limit

    with pytest.raises(ValidationError):
        ChatRequest(message="a" * (limit + 1))


def test_output_limit_consistency(agent_settings):
    limit = agent_settings.agent_max_output_length

    assert limit == DEFAULT_GUARDRAIL_CONFIG.max_output_length

    data = {
        "conversation_id": uuid4(),
        "message_id": uuid4(),
        "request_id": uuid4(),
        "response_type": AgentResponseType.GENERAL_RESPONSE,
        "message_code": AgentMessageCode.GREETING,
        "created_at": datetime.now(timezone.utc),
    }

    response = ChatResponse(message="a" * limit, **data)

    assert len(response.message) == limit

    with pytest.raises(ValidationError):
        ChatResponse(message="a" * (limit + 1), **data)


def test_tool_limit_consistency(agent_settings):
    assert (
        agent_settings.agent_max_tool_calls
        == DEFAULT_GUARDRAIL_CONFIG.max_tool_calls
    )


def test_chat_response_to_conversation_message():
    response = ChatResponse(
        conversation_id=uuid4(),
        message_id=uuid4(),
        request_id=uuid4(),
        response_type=AgentResponseType.GENERAL_RESPONSE,
        message_code=AgentMessageCode.GREETING,
        message="Welcome to your banking assistant.",
        created_at=datetime.now(timezone.utc),
    )

    history_message = ConversationMessageResponse(
        conversation_id=response.conversation_id,
        message_id=response.message_id,
        request_id=response.request_id,
        role=MessageRole.ASSISTANT,
        content=response.message,
        sequence_number=1,
        created_at=response.created_at,
    )

    assert history_message.content == response.message
    assert history_message.message_id == response.message_id
    assert history_message.request_id == response.request_id
    assert (
        history_message.conversation_id
        == response.conversation_id
    )
    assert history_message.created_at == response.created_at


@pytest.mark.parametrize(
    "field,value",
    [
        ("user_id", str(uuid4())),
        ("request_id", str(uuid4())),
        ("role", "ADMIN"),
        ("permissions", ["transfer:initiate"]),
        ("confirmed", True),
        ("human_review_approved", True),
        ("tool_name", "initiate_transfer"),
    ],
)
def test_chat_rejects_trusted_fields(field, value):
    with pytest.raises(ValidationError):
        ChatRequest.model_validate(
            {
                "message": "Check my balance.",
                field: value,
            }
        )


@pytest.mark.parametrize("tool_name", list(AgentToolName))
def test_context_supports_registered_tools(tool_name):
    context = AgentExecutionContext(
        user_id=uuid4(),
        request_id=uuid4(),
        conversation_id=uuid4(),
    )

    assert context.allows_tool(tool_name) is True


@pytest.mark.parametrize("code", list(AgentErrorCode))
def test_error_contract_consistency(code):
    request_id = uuid4()

    response = build_agent_error(
        code,
        request_id=request_id,
    )

    exception = AgentException(code)

    expected_status, expected_message = ERROR_SPECS[code]

    assert response.success is False
    assert response.error.code == code
    assert response.error.message == expected_message
    assert response.error.request_id == request_id
    assert response.error.details == ()

    assert exception.status_code == expected_status
    assert exception.code == code.value
    assert exception.message == expected_message

    serialized = response.model_dump(mode="json")

    assert serialized["error"]["code"] == code.value
    assert serialized["error"]["request_id"] == str(request_id)
    assert serialized["error"]["details"] == []