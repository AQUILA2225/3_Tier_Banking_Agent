import re

from datetime import datetime
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    BeforeValidator,
    AfterValidator,
    field_validator,
    model_validator
)

from app.models import TransactionStatus


# --------------------------------------------------
# Monetary constants
# --------------------------------------------------

MIN_TRANSFER_AMOUNT = Decimal("0.01")

MAX_TRANSFER_AMOUNT = Decimal(
    "9999999999999999.99"
)

MONEY_PRECISION = Decimal("0.01")

AMOUNT_PATTERN = re.compile(
    r"[0-9]{1,16}(?:\.[0-9]{1,2})?"
)


# --------------------------------------------------
# Monetary input validation
# --------------------------------------------------

def validate_amount_input(value):

    if isinstance(value, (float, bool)):
        raise ValueError(
            "Amount must use an exact decimal value."
        )

    if isinstance(value, str):

        if AMOUNT_PATTERN.fullmatch(value) is None:
            raise ValueError(
                "Invalid monetary amount format."
            )

        return Decimal(value)

    if isinstance(value, int):
        return Decimal(value)

    if isinstance(value, Decimal):
        return value

    raise ValueError(
        "Invalid monetary amount type."
    )


def normalize_transfer_amount(
    value: Decimal
) -> Decimal:

    if not value.is_finite():
        raise ValueError(
            "Amount must be finite."
        )

    if value.as_tuple().exponent < -2:
        raise ValueError(
            "Amount cannot exceed two decimal places."
        )

    return value.quantize(MONEY_PRECISION)


# --------------------------------------------------
# Reusable schema types
# --------------------------------------------------

TransferAmount = Annotated[
    Decimal,

    BeforeValidator(validate_amount_input),

    Field(
        ge=MIN_TRANSFER_AMOUNT,
        le=MAX_TRANSFER_AMOUNT,
        max_digits=18,
        decimal_places=2,
        allow_inf_nan=False
    ),

    AfterValidator(normalize_transfer_amount)
]


TransactionDescription = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        min_length=1,
        max_length=255,
        strict=True
    )
]


CurrencyCode = Literal["INR"]


# --------------------------------------------------
# Transfer request
# --------------------------------------------------

class TransferRequest(BaseModel):

    model_config = ConfigDict(
        extra="forbid",
        hide_input_in_errors=True,
        frozen=True
    )

    source_account_id: UUID

    beneficiary_id: UUID

    amount: TransferAmount

    idempotency_key: UUID

    description: TransactionDescription | None = None

    @field_validator(
        "source_account_id",
        "beneficiary_id",
        "idempotency_key"
    )
    @classmethod
    def validate_uuid(cls, value: UUID) -> UUID:

        if value.int == 0:
            raise ValueError(
                "UUID cannot be empty."
            )

        return value

    @field_validator("description")
    @classmethod
    def validate_description(
        cls,
        value: str | None
    ) -> str | None:

        if value is not None and not value.isprintable():

            raise ValueError(
                "Description contains invalid characters."
            )

        return value


# --------------------------------------------------
# Transaction response
# --------------------------------------------------

class TransactionResponse(BaseModel):

    model_config = ConfigDict(
        from_attributes=True,
        frozen=True,
        hide_input_in_errors=True
    )

    id: UUID

    source_account_id: UUID

    beneficiary_id: UUID

    amount: TransferAmount

    currency: CurrencyCode

    status: TransactionStatus

    description: TransactionDescription | None = None

    created_at: datetime

    updated_at: datetime


# --------------------------------------------------
# Paginated transaction history
# --------------------------------------------------

class TransactionListResponse(BaseModel):

    model_config = ConfigDict(
        frozen=True,
        hide_input_in_errors=True
    )

    transactions: tuple[TransactionResponse, ...]

    total: int = Field(ge=0)

    limit: int = Field(ge=1, le=100)

    offset: int = Field(ge=0)

    @model_validator(mode="after")
    def validate_pagination(self):

        count = len(self.transactions)

        if count > self.limit:
            raise ValueError(
                "Transaction count exceeds page limit."
            )

        expected_count = min(
            self.limit,
            max(self.total - self.offset, 0)
        )

        if count != expected_count:
            raise ValueError(
                "Inconsistent transaction pagination."
            )

        return self