from decimal import Decimal
from enum import Enum
from typing import Annotated
from uuid import UUID

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StringConstraints,
)


class AgentToolName(str, Enum):

    GET_ACCOUNTS = "get_accounts"
    GET_ACCOUNT_BALANCE = "get_account_balance"
    GET_BENEFICIARIES = "get_beneficiaries"
    GET_TRANSACTION_HISTORY = "get_transaction_history"
    GET_TRANSACTION_STATUS = "get_transaction_status"
    INITIATE_TRANSFER = "initiate_transfer"


def validate_uuid(value: object) -> UUID:

    if type(value) is not str:
        raise ValueError("UUID must be a string.")

    try:
        parsed = UUID(value)
    except ValueError:
        raise ValueError("Invalid UUID.") from None

    if parsed.int == 0:
        raise ValueError("Nil UUID is not permitted.")

    if str(parsed) != value:
        raise ValueError("UUID must use canonical format.")

    return parsed


def validate_amount(value: object) -> Decimal:

    if type(value) is not str:
        raise ValueError(
            "Transfer amount must be a decimal string."
        )

    import re

    if not re.fullmatch(
        r"[0-9]{1,16}(?:\.[0-9]{1,2})?",
        value,
    ):
        raise ValueError("Invalid transfer amount format.")

    return Decimal(value)


ToolUUID = Annotated[
    UUID,
    BeforeValidator(validate_uuid),
]

ToolAmount = Annotated[
    Decimal,
    Field(
        gt=Decimal("0"),
        le=Decimal("9999999999999999.99"),
        max_digits=18,
        decimal_places=2,
    ),
    BeforeValidator(validate_amount),
]

ToolDescription = Annotated[
    str,
    StringConstraints(
        strict=True,
        strip_whitespace=True,
        min_length=1,
        max_length=255,
    ),
]


class ToolArguments(BaseModel):

    model_config = ConfigDict(
        frozen=True,
        extra="forbid",
        strict=True,
        hide_input_in_errors=True,
    )


class GetAccountsArguments(ToolArguments):
    pass


class GetAccountBalanceArguments(ToolArguments):

    account_id: ToolUUID


class GetBeneficiariesArguments(ToolArguments):
    pass


class GetTransactionHistoryArguments(ToolArguments):

    limit: int = Field(
        default=20,
        ge=1,
        le=100,
    )

    offset: int = Field(
        default=0,
        ge=0,
        le=10000,
    )


class GetTransactionStatusArguments(ToolArguments):

    transaction_id: ToolUUID


class InitiateTransferArguments(ToolArguments):

    source_account_id: ToolUUID
    beneficiary_id: ToolUUID
    amount: ToolAmount
    description: ToolDescription | None = None

    @staticmethod
    def _validate_description(
        description: str | None,
    ) -> str | None:

        if description is not None:
            if not description.isprintable():
                raise ValueError(
                    "Description contains invalid characters."
                )

        return description

    from pydantic import field_validator

    @field_validator("description")
    @classmethod
    def validate_description(
        cls,
        value: str | None,
    ) -> str | None:

        return cls._validate_description(value)