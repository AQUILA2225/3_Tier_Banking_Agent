from uuid import UUID, uuid4

import pytest
from pydantic import ValidationError

from app.core.exceptions import AppException
from app.schemas.agent_error import (
    AgentErrorCode, AgentErrorDetail, AgentErrorResponse,
    AgentException, ERROR_SPECS, build_agent_error,
)


@pytest.mark.parametrize("code,status", [
    (AgentErrorCode.INVALID_REQUEST, 422),
    (AgentErrorCode.ACCESS_DENIED, 403),
    (AgentErrorCode.CONVERSATION_NOT_FOUND, 404),
    (AgentErrorCode.CONVERSATION_CLOSED, 409),
    (AgentErrorCode.CONVERSATION_BUSY, 409),
    (AgentErrorCode.RATE_LIMIT_EXCEEDED, 429),
    (AgentErrorCode.INVALID_LLM_RESPONSE, 502),
    (AgentErrorCode.LLM_UNAVAILABLE, 503),
    (AgentErrorCode.GUARDRAIL_UNAVAILABLE, 503),
    (AgentErrorCode.TIMEOUT, 504),
    (AgentErrorCode.INTERNAL_ERROR, 500),
])
def test_error_contract(code, status):
    request_id = uuid4()
    response = build_agent_error(code, request_id=request_id)
    exc = AgentException(code)
    assert isinstance(exc, AppException)
    assert exc.status_code == status
    assert response.model_dump(mode="json") == {
        "success": False,
        "error": {"code": exc.code, "message": exc.message,
                  "details": [], "request_id": str(request_id)},
    }
    assert AgentErrorResponse.model_validate_json(response.model_dump_json()) == response


def test_mapping_complete():
    assert set(ERROR_SPECS) == set(AgentErrorCode)


def test_mapping_immutable():
    with pytest.raises(TypeError):
        ERROR_SPECS[AgentErrorCode.TIMEOUT] = (200, "unsafe")


def test_missing_request_id():
    assert build_agent_error(AgentErrorCode.TIMEOUT).error.request_id is None


@pytest.mark.parametrize("value", ["AGENT_TIMEOUT", None, 123])
def test_invalid_factory_code(value):
    with pytest.raises(TypeError):
        build_agent_error(value)
    with pytest.raises(TypeError):
        AgentException(value)


@pytest.mark.parametrize("value", ["invalid", str(uuid4()), 123])
def test_invalid_factory_request_id(value):
    with pytest.raises(TypeError):
        build_agent_error(AgentErrorCode.TIMEOUT, request_id=value)


def test_nil_request_id():
    with pytest.raises(ValidationError):
        build_agent_error(AgentErrorCode.TIMEOUT, request_id=UUID(int=0))


@pytest.mark.parametrize("changes", [
    {"message": "secret provider exception"},
    {"details": ["secret"]},
    {"code": "UNKNOWN"},
    {"request_id": "invalid"},
    {"debug": "secret"},
])
def test_invalid_detail(changes):
    data = build_agent_error(AgentErrorCode.TIMEOUT).error.model_dump()
    data.update(changes)
    with pytest.raises(ValidationError):
        AgentErrorDetail.model_validate(data)


@pytest.mark.parametrize("value", [True, 0, "false", None])
def test_invalid_success(value):
    with pytest.raises(ValidationError):
        AgentErrorResponse(success=value, error=build_agent_error(AgentErrorCode.TIMEOUT).error)


def test_immutable():
    response = build_agent_error(AgentErrorCode.TIMEOUT)
    with pytest.raises(ValidationError):
        response.error.message = "unsafe"


def test_revalidate_nested_detail():
    detail = build_agent_error(AgentErrorCode.TIMEOUT).error
    unsafe = detail.model_copy(update={"message": "secret"})
    with pytest.raises(ValidationError):
        AgentErrorResponse(error=unsafe)


def test_error_string_hides_input():
    with pytest.raises(ValidationError) as exc:
        AgentErrorDetail(code=AgentErrorCode.TIMEOUT, message="secret-marker")
    assert "secret-marker" not in str(exc.value)

