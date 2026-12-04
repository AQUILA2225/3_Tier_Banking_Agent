from datetime import datetime
from decimal import Decimal
from typing import Literal
from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    StrictBool,
    field_validator,
)

from app.schemas.confirmation import ConfirmationEvidence


class ConfirmTransferRequest(BaseModel):

    model_config = ConfigDict(
        frozen=True,
        extra="forbid",
        hide_input_in_errors=True,
    )

    confirmation_id: UUID

    confirmed: StrictBool

    @field_validator("confirmation_id")
    @classmethod
    def validate_confirmation_id(
        cls,
        value: UUID,
    ) -> UUID:

        if value.int == 0:

            raise ValueError(
                "Invalid confirmation ID."
            )

        return value

    @field_validator("confirmed")
    @classmethod
    def validate_explicit_consent(
        cls,
        value: bool,
    ) -> bool:

        if value is not True:

            raise ValueError(
                "Explicit customer confirmation is required."
            )

        return value


class ConfirmationResponse(BaseModel):

    model_config = ConfigDict(
        frozen=True,
        extra="forbid",
        hide_input_in_errors=True,
    )

    confirmation_id: UUID

    transaction_id: UUID

    source_account_id: UUID

    beneficiary_id: UUID

    amount: Decimal

    currency: Literal["INR"]

    description: str | None

    issued_at: datetime

    expires_at: datetime

    confirmed_at: datetime | None

    @classmethod
    def from_evidence(
        cls,
        evidence: ConfirmationEvidence,
    ) -> "ConfirmationResponse":

        return cls(
            confirmation_id=evidence.confirmation_id,
            transaction_id=evidence.transfer.transaction_id,
            source_account_id=(
                evidence.transfer.source_account_id
            ),
            beneficiary_id=evidence.transfer.beneficiary_id,
            amount=evidence.transfer.amount,
            currency=evidence.transfer.currency,
            description=evidence.transfer.description,
            issued_at=evidence.issued_at,
            expires_at=evidence.expires_at,
            confirmed_at=evidence.confirmed_at,
        )