from datetime import datetime, timezone
from typing import Annotated
from unicodedata import category
from uuid import UUID

from pydantic import (
    AfterValidator, BaseModel, ConfigDict, Field, StrictStr,
    AwareDatetime, field_validator,
)

from app.guardrails.config import DEFAULT_GUARDRAIL_CONFIG
from app.schemas.agent_output import AgentOutput
from app.schemas.agent_tool import ToolUUID


def validate_message(value: str) -> str:
    if not value.strip():
        raise ValueError("Message must not be blank.")
    if any(category(char) in {"Cc", "Cs"} and char not in "\t\n\r"
        for char in value):
            raise ValueError("Message contains invalid characters.")
    return value


def validate_non_nil_uuid(value: UUID) -> UUID:
    if value.int == 0:
        raise ValueError("Nil UUID is not permitted.")
    return value


ResponseUUID = Annotated[UUID, Field(strict=True), AfterValidator(validate_non_nil_uuid)]
InputMessage = Annotated[
    StrictStr,
    Field(min_length=1, max_length=DEFAULT_GUARDRAIL_CONFIG.max_input_length),
    AfterValidator(validate_message),
]
OutputMessage = Annotated[
    StrictStr,
    Field(min_length=1, max_length=DEFAULT_GUARDRAIL_CONFIG.max_output_length),
    AfterValidator(validate_message),
]


class ChatRequest(BaseModel):
    model_config = ConfigDict(
        frozen=True, extra="forbid", hide_input_in_errors=True,
        revalidate_instances="always",
    )

    conversation_id: ToolUUID | None = None
    message: InputMessage


class ChatResponse(AgentOutput):
    model_config = ConfigDict(
        frozen=True, extra="forbid", hide_input_in_errors=True,
        revalidate_instances="always",
    )

    conversation_id: ResponseUUID
    message_id: ResponseUUID
    request_id: ResponseUUID
    message: OutputMessage
    created_at: AwareDatetime = Field(strict=True)

    @field_validator("created_at")
    @classmethod
    def normalize_timestamp(cls, value: datetime) -> datetime:
        return value.astimezone(timezone.utc)
