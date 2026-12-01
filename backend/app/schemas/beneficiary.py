from datetime import datetime
from typing import Annotated
from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator
)

from app.schemas.account import AccountNumber


# --------------------------------------------------
# Reusable field types
# --------------------------------------------------

BeneficiaryNickname = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        min_length=1,
        max_length=100,
        strict=True
    )
]

MaskedAccountNumber = Annotated[
    str,
    Field(
        min_length=1,
        max_length=20,
        pattern=r"^(?:\*{1,4}|\*{1,16}[0-9]{4})$"
    )
]


# --------------------------------------------------
# Account number masking
# --------------------------------------------------

def mask_account_number(
    account_number: str
) -> str:

    if (
        not isinstance(account_number, str)
        or not 1 <= len(account_number) <= 20
        or not account_number.isascii()
        or not account_number.isdigit()
    ):

        raise ValueError("Invalid account number.")

    if len(account_number) <= 4:

        return "*" * len(account_number)

    return (
        "*" * (len(account_number) - 4)
        + account_number[-4:]
    )


# --------------------------------------------------
# Common request configuration
# --------------------------------------------------

class BeneficiaryRequest(BaseModel):

    model_config = ConfigDict(
        extra="forbid",
        hide_input_in_errors=True,
        frozen=True
    )

    nickname: BeneficiaryNickname

    @field_validator("nickname")
    @classmethod
    def validate_nickname(
        cls,
        value: str
    ) -> str:

        if not value.isprintable():

            raise ValueError(
                "Nickname contains invalid characters."
            )

        return value


# --------------------------------------------------
# Create beneficiary request
# --------------------------------------------------

class BeneficiaryCreateRequest(BeneficiaryRequest):

    account_number: AccountNumber


# --------------------------------------------------
# Update beneficiary request
# --------------------------------------------------

class BeneficiaryUpdateRequest(BeneficiaryRequest):

    pass


# --------------------------------------------------
# Beneficiary response
# --------------------------------------------------

class BeneficiaryResponse(BaseModel):

    model_config = ConfigDict(
        frozen=True,
        hide_input_in_errors=True
    )

    id: UUID

    nickname: BeneficiaryNickname

    masked_account_number: MaskedAccountNumber

    is_active: bool

    created_at: datetime


# --------------------------------------------------
# Beneficiary collection response
# --------------------------------------------------

class BeneficiaryListResponse(BaseModel):

    model_config = ConfigDict(
        frozen=True,
        hide_input_in_errors=True
    )

    beneficiaries: tuple[BeneficiaryResponse, ...]

    @property
    def total(self) -> int:

        return len(self.beneficiaries)