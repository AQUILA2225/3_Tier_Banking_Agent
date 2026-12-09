from enum import Enum
from types import MappingProxyType
from typing import Literal, Self
from uuid import UUID
from pydantic import BaseModel, ConfigDict, StrictStr, model_validator
from app.core.exceptions import AppException

class AgentErrorCode(str, Enum):
    INVALID_REQUEST = "AGENT_INVALID_REQUEST"
    ACCESS_DENIED = "AGENT_ACCESS_DENIED"
    CONVERSATION_NOT_FOUND = "AGENT_CONVERSATION_NOT_FOUND"
    CONVERSATION_CLOSED = "AGENT_CONVERSATION_CLOSED"
    CONVERSATION_BUSY = "AGENT_CONVERSATION_BUSY"
    RATE_LIMIT_EXCEEDED = "AGENT_RATE_LIMIT_EXCEEDED"
    INVALID_LLM_RESPONSE = "AGENT_INVALID_LLM_RESPONSE"
    LLM_UNAVAILABLE = "AGENT_LLM_UNAVAILABLE"
    GUARDRAIL_UNAVAILABLE = "AGENT_GUARDRAIL_UNAVAILABLE"
    TIMEOUT = "AGENT_TIMEOUT"
    INTERNAL_ERROR = "AGENT_INTERNAL_ERROR"

ERROR_SPECS = MappingProxyType({
    AgentErrorCode.INVALID_REQUEST: (422, "Invalid agent request."),
    AgentErrorCode.ACCESS_DENIED: (403, "Access denied."),
    AgentErrorCode.CONVERSATION_NOT_FOUND: (404, "Conversation not found."),
    AgentErrorCode.CONVERSATION_CLOSED: (409, "Conversation is closed."),
    AgentErrorCode.CONVERSATION_BUSY: (409, "Conversation is busy."),
    AgentErrorCode.RATE_LIMIT_EXCEEDED: (429, "Agent request limit exceeded."),
    AgentErrorCode.INVALID_LLM_RESPONSE: (502, "Agent returned an invalid response."),
    AgentErrorCode.LLM_UNAVAILABLE: (503, "AI service temporarily unavailable."),
    AgentErrorCode.GUARDRAIL_UNAVAILABLE: (503, "Agent safety checks unavailable."),
    AgentErrorCode.TIMEOUT: (504, "Agent request timed out."),
    AgentErrorCode.INTERNAL_ERROR: (500, "An unexpected agent error occurred."),
})

class AgentErrorDetail(BaseModel):
    model_config = ConfigDict(
        frozen=True, extra="forbid", hide_input_in_errors=True,
        revalidate_instances="always",
    )
    code: AgentErrorCode
    message: StrictStr
    details: tuple[()] = ()
    request_id: UUID | None = None

    @model_validator(mode="after")
    def validate_error(self) -> Self:
        if self.message != ERROR_SPECS[self.code][1]:
            raise ValueError("Invalid agent error message.")
        if self.request_id is not None and self.request_id.int == 0:
            raise ValueError("Nil request ID is not permitted.")
        return self

class AgentErrorResponse(BaseModel):
    model_config = ConfigDict(
        frozen=True, extra="forbid", hide_input_in_errors=True,
        revalidate_instances="always",
    )
    success: Literal[False] = False
    error: AgentErrorDetail

    @model_validator(mode="before")
    @classmethod
    def validate_success(cls, value: object) -> object:
        if isinstance(value, dict) and value.get("success", False) is not False:
            raise ValueError("Error response must indicate failure.")
        return value

def build_agent_error(
    code: AgentErrorCode, *, request_id: UUID | None = None,
) -> AgentErrorResponse:
    if not isinstance(code, AgentErrorCode):
        raise TypeError("Invalid agent error code.")
    if request_id is not None and not isinstance(request_id, UUID):
        raise TypeError("Request ID must be a UUID.")
    return AgentErrorResponse(error=AgentErrorDetail(
        code=code, message=ERROR_SPECS[code][1], request_id=request_id,
    ))

class AgentException(AppException):
    def __init__(self, code: AgentErrorCode):
        if not isinstance(code, AgentErrorCode):
            raise TypeError("Invalid agent error code.")
        status_code, message = ERROR_SPECS[code]
        super().__init__(message=message, code=code.value,
                        status_code=status_code, details=[])
