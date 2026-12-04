from enum import Enum
from typing import Self

from pydantic import (
    BaseModel,
    ConfigDict,
    model_validator,
)


class AgentResponseType(str, Enum):

    GENERAL_RESPONSE = "GENERAL_RESPONSE"
    ACCOUNT_INFORMATION = "ACCOUNT_INFORMATION"
    TRANSACTION_INFORMATION = "TRANSACTION_INFORMATION"
    CONFIRMATION_REQUIRED = "CONFIRMATION_REQUIRED"
    HUMAN_REVIEW_REQUIRED = "HUMAN_REVIEW_REQUIRED"
    REQUEST_REJECTED = "REQUEST_REJECTED"


class AgentMessageCode(str, Enum):

    GREETING = "GREETING"
    ASK_FOR_DETAILS = "ASK_FOR_DETAILS"
    BANKING_HELP = "BANKING_HELP"
    ACCOUNT_DETAILS_AVAILABLE = "ACCOUNT_DETAILS_AVAILABLE"
    TRANSACTION_DETAILS_AVAILABLE = "TRANSACTION_DETAILS_AVAILABLE"
    CONFIRM_TRANSFER = "CONFIRM_TRANSFER"
    WAIT_FOR_REVIEW = "WAIT_FOR_REVIEW"
    UNSUPPORTED_REQUEST = "UNSUPPORTED_REQUEST"
    REQUEST_BLOCKED = "REQUEST_BLOCKED"


class AgentOutput(BaseModel):

    model_config = ConfigDict(
        frozen=True,
        extra="forbid",
        hide_input_in_errors=True,
    )

    response_type: AgentResponseType
    message_code: AgentMessageCode

    @model_validator(mode="after")
    def validate_response_type(self) -> Self:

        allowed_messages = {
            AgentResponseType.GENERAL_RESPONSE: {
                AgentMessageCode.GREETING,
                AgentMessageCode.ASK_FOR_DETAILS,
                AgentMessageCode.BANKING_HELP,
            },

            AgentResponseType.ACCOUNT_INFORMATION: {
                AgentMessageCode.ACCOUNT_DETAILS_AVAILABLE,
            },

            AgentResponseType.TRANSACTION_INFORMATION: {
                AgentMessageCode.TRANSACTION_DETAILS_AVAILABLE,
            },

            AgentResponseType.CONFIRMATION_REQUIRED: {
                AgentMessageCode.CONFIRM_TRANSFER,
            },

            AgentResponseType.HUMAN_REVIEW_REQUIRED: {
                AgentMessageCode.WAIT_FOR_REVIEW,
            },

            AgentResponseType.REQUEST_REJECTED: {
                AgentMessageCode.UNSUPPORTED_REQUEST,
                AgentMessageCode.REQUEST_BLOCKED,
            },
        }

        if self.message_code not in allowed_messages[
            self.response_type
        ]:
            raise ValueError(
                "Message code does not match response type."
            )

        return self