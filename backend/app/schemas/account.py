from datetime import datetime
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    field_validator
)

from app.models import (
    AccountType,
    AccountStatus
)


# --------------------------------------------------
# Reusable field types
# --------------------------------------------------

MoneyAmount = Annotated[
    Decimal,
    Field(
        ge=Decimal("0.00"),
        max_digits=18,
        decimal_places=2,
        allow_inf_nan=False
    )
]

AccountNumber = Annotated[
    str,
    Field(
        min_length=1,
        max_length=20,
        pattern=r"^[0-9]+$"
    )
]

CurrencyCode = Literal["INR"]


# --------------------------------------------------
# Common account response fields
# --------------------------------------------------

class AccountBaseResponse(BaseModel):

    model_config = ConfigDict(
        from_attributes=True,
        frozen=True,
        hide_input_in_errors=True
    )

    id: UUID

    account_number: AccountNumber

    account_type: AccountType

    balance: MoneyAmount

    currency: CurrencyCode

    status: AccountStatus

    @field_validator("balance", mode="before")
    @classmethod
    def reject_float_balance(cls, value):

        if isinstance(value, (float, bool)):

            raise ValueError(
                "Balance must use an exact decimal value."
            )

        return value

    @field_validator("balance")
    @classmethod
    def normalize_balance(
        cls,
        value: Decimal
    ) -> Decimal:

        return value.quantize(
            Decimal("0.01")
        )


# --------------------------------------------------
# Individual account response
# --------------------------------------------------

class AccountResponse(AccountBaseResponse):

    created_at: datetime

    updated_at: datetime


# --------------------------------------------------
# Account balance response
# --------------------------------------------------

class AccountBalanceResponse(AccountBaseResponse):

    pass


# --------------------------------------------------
# Account collection response
# --------------------------------------------------

class AccountListResponse(BaseModel):

    model_config = ConfigDict(
        frozen=True,
        hide_input_in_errors=True
    )

    accounts: tuple[AccountResponse, ...]

    @property
    def total(self) -> int:

        return len(self.accounts)