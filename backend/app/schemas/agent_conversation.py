from datetime import datetime, timezone
from enum import Enum
from typing import Self

from pydantic import (
    AwareDatetime, BaseModel, ConfigDict, Field, model_validator,
    field_validator,
)

from app.guardrails.config import DEFAULT_GUARDRAIL_CONFIG
from app.schemas.agent_chat import ResponseUUID, OutputMessage


class ConversationStatus(str, Enum):
    ACTIVE = "ACTIVE"
    CLOSED = "CLOSED"


class MessageRole(str, Enum):
    USER = "USER"
    ASSISTANT = "ASSISTANT"


class ConversationSchema(BaseModel):
    model_config = ConfigDict(
        frozen=True, extra="forbid", hide_input_in_errors=True,
        revalidate_instances="always",
    )


class ConversationResponse(ConversationSchema):
    conversation_id: ResponseUUID
    status: ConversationStatus
    created_at: AwareDatetime = Field(strict=True)
    updated_at: AwareDatetime = Field(strict=True)

    @field_validator("created_at", "updated_at")
    @classmethod
    def normalize_timestamp(cls, value: datetime) -> datetime:
        return value.astimezone(timezone.utc)

    @model_validator(mode="after")
    def validate_timestamps(self) -> Self:
        if self.updated_at < self.created_at:
            raise ValueError("Updated timestamp precedes creation.")
        return self


class ConversationMessageResponse(ConversationSchema):
    message_id: ResponseUUID
    conversation_id: ResponseUUID
    request_id: ResponseUUID
    role: MessageRole
    content: OutputMessage
    sequence_number: int = Field(strict=True, ge=1, le=2147483647)
    created_at: AwareDatetime = Field(strict=True)

    @field_validator("created_at")
    @classmethod
    def normalize_timestamp(cls, value: datetime) -> datetime:
        return value.astimezone(timezone.utc)

    @model_validator(mode="after")
    def validate_role_content(self) -> Self:
        if (self.role == MessageRole.USER and
                len(self.content) > DEFAULT_GUARDRAIL_CONFIG.max_input_length):
            raise ValueError("User message exceeds input limit.")
        return self


class ConversationPage(ConversationSchema):
    limit: int = Field(strict=True, ge=1, le=100)
    offset: int = Field(strict=True, ge=0, le=10000)
    has_more: bool = Field(strict=True)


class ConversationListResponse(ConversationPage):
    items: tuple[ConversationResponse, ...] = Field(max_length=100)

    @model_validator(mode="after")
    def validate_page(self) -> Self:
        if len(self.items) > self.limit:
            raise ValueError("Page exceeds limit.")
        if self.has_more and len(self.items) != self.limit:
            raise ValueError("Incomplete page cannot indicate more results.")
        if len({item.conversation_id for item in self.items}) != len(self.items):
            raise ValueError("Duplicate conversation identifiers.")
        return self


class ConversationHistoryResponse(ConversationPage):
    conversation_id: ResponseUUID
    items: tuple[ConversationMessageResponse, ...] = Field(max_length=100)

    @model_validator(mode="after")
    def validate_history(self) -> Self:
        if len(self.items) > self.limit:
            raise ValueError("Page exceeds limit.")
        if self.has_more and len(self.items) != self.limit:
            raise ValueError("Incomplete page cannot indicate more results.")
        previous = 0
        seen = set()
        for item in self.items:
            if item.conversation_id != self.conversation_id:
                raise ValueError("Message belongs to another conversation.")
            if item.sequence_number <= previous or item.message_id in seen:
                raise ValueError("Messages must be unique and ordered.")
            previous = item.sequence_number
            seen.add(item.message_id)
        return self
