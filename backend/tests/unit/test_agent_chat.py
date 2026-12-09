from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import pytest
from pydantic import ValidationError

from app.guardrails.config import DEFAULT_GUARDRAIL_CONFIG
from app.schemas.agent_chat import ChatRequest, ChatResponse
from app.schemas.agent_output import AgentMessageCode, AgentResponseType

pytestmark = pytest.mark.unit


def response_data():
    return dict(conversation_id=uuid4(), message_id=uuid4(), request_id=uuid4(),
                response_type=AgentResponseType.GENERAL_RESPONSE,
                message_code=AgentMessageCode.GREETING, message="Welcome.",
                created_at=datetime.now(timezone.utc))


def test_new_conversation():
    assert ChatRequest(message="Hello").conversation_id is None


def test_existing_conversation():
    identifier = uuid4()
    assert ChatRequest(conversation_id=str(identifier), message="Hello").conversation_id == identifier


@pytest.mark.parametrize("value", ["", " \t\n", 123, True, None, "a\x00b", "\ud800", "x" * (DEFAULT_GUARDRAIL_CONFIG.max_input_length + 1)])
def test_invalid_request_message(value):
    with pytest.raises(ValidationError):
        ChatRequest(message=value)


@pytest.mark.parametrize("value", ["bad", str(UUID(int=0)), "AAAAAAAA-AAAA-4AAA-8AAA-AAAAAAAAAAAA", uuid4(), 1])
def test_invalid_conversation_id(value):
    with pytest.raises(ValidationError):
        ChatRequest(message="Hello", conversation_id=value)


@pytest.mark.parametrize("field", ["user_id", "role", "permissions", "approved"])
def test_unknown_request_fields(field):
    with pytest.raises(ValidationError):
        ChatRequest(message="Hello", **{field: "untrusted"})


def test_input_boundary():
    text = "x" * DEFAULT_GUARDRAIL_CONFIG.max_input_length
    assert ChatRequest(message=text).message == text


def test_multilingual_message_preserved():
    text = "  ನಮಸ್ಕಾರ\nHello  "
    assert ChatRequest(message=text).message == text


def test_request_frozen():
    request = ChatRequest(message="Hello")
    with pytest.raises(ValidationError):
        request.message = "Changed"


def test_valid_response():
    data = response_data()
    response = ChatResponse(**data)
    assert response.model_dump(mode="json")["request_id"] == str(data["request_id"])


@pytest.mark.parametrize("field", ["conversation_id", "message_id", "request_id"])
@pytest.mark.parametrize("value", [UUID(int=0), "invalid"])
def test_invalid_response_ids(field, value):
    data = response_data()
    data[field] = value
    with pytest.raises(ValidationError):
        ChatResponse(**data)


@pytest.mark.parametrize("value", ["", "  ", 12, "a\x00b", "x" * (DEFAULT_GUARDRAIL_CONFIG.max_output_length + 1)])
def test_invalid_response_message(value):
    data = response_data()
    data["message"] = value
    with pytest.raises(ValidationError):
        ChatResponse(**data)


def test_output_boundary():
    data = response_data()
    data["message"] = "x" * DEFAULT_GUARDRAIL_CONFIG.max_output_length
    assert ChatResponse(**data).message == data["message"]


def test_mismatched_response_code():
    data = response_data()
    data["message_code"] = AgentMessageCode.CONFIRM_TRANSFER
    with pytest.raises(ValidationError):
        ChatResponse(**data)


def test_naive_timestamp_rejected():
    data = response_data()
    data["created_at"] = datetime(2026, 1, 1)
    with pytest.raises(ValidationError):
        ChatResponse(**data)


def test_timestamp_normalized():
    data = response_data()
    data["created_at"] = datetime(2026, 1, 1, 12, tzinfo=timezone(timedelta(hours=5, minutes=30)))
    assert ChatResponse(**data).created_at == datetime(2026, 1, 1, 6, 30, tzinfo=timezone.utc)
    assert ChatResponse(**data).created_at.tzinfo is timezone.utc


def test_response_extra_rejected():
    with pytest.raises(ValidationError):
        ChatResponse(**response_data(), approved=True)


def test_response_frozen():
    response = ChatResponse(**response_data())
    with pytest.raises(ValidationError):
        response.message = "Changed"


def test_validation_error_string_hides_input():
    with pytest.raises(ValidationError) as exc:
        ChatRequest(message="secret-marker\x00")
    assert "secret-marker" not in str(exc.value)
