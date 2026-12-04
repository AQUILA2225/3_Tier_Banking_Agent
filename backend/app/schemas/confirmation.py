from datetime import datetime, timedelta
from decimal import Decimal
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)


ConfirmationAmount = Annotated[
    Decimal,
    Field(
        gt=Decimal("0"),
        le=Decimal("9999999999999999.99"),
        max_digits=18,
        decimal_places=2,
    ),
]


class ConfirmationModel(BaseModel):

    model_config = ConfigDict(
        frozen=True,
        strict=True,
        extra="forbid",
        hide_input_in_errors=True,
    )


class TransferSnapshot(ConfirmationModel):

    customer_id: UUID
    transaction_id: UUID
    source_account_id: UUID
    beneficiary_id: UUID
    destination_account_id: UUID

    amount: ConfirmationAmount

    currency: Literal["INR"] = "INR"

    description: str | None = Field(
        default=None,
        min_length=1,
        max_length=255,
    )

    @field_validator(
        "customer_id",
        "transaction_id",
        "source_account_id",
        "beneficiary_id",
        "destination_account_id",
    )
    @classmethod
    def validate_uuid(cls, value: UUID) -> UUID:

        if value.int == 0:
            raise ValueError("Nil UUID is not permitted.")

        return value

    @field_validator("description")
    @classmethod
    def validate_description(
        cls,
        value: str | None,
    ) -> str | None:

        if value is not None:

            if not value.isprintable():
                raise ValueError(
                    "Invalid description characters."
                )

            if not value.strip() or value != value.strip():
                raise ValueError(
                    "Invalid description whitespace."
                )

        return value

    @model_validator(mode="after")
    def validate_accounts(self) -> Self:

        if (
            self.source_account_id
            == self.destination_account_id
        ):
            raise ValueError(
                "Source and destination must be different."
            )

        return self


class ConfirmationEvidence(ConfirmationModel):

    confirmation_id: UUID

    transfer: TransferSnapshot

    issued_at: datetime
    expires_at: datetime

    confirmed_at: datetime | None = None
    consumed_at: datetime | None = None

    @field_validator("confirmation_id")
    @classmethod
    def validate_confirmation_id(
        cls,
        value: UUID,
    ) -> UUID:

        if value.int == 0:
            raise ValueError(
                "Nil confirmation ID is not permitted."
            )

        return value

    @field_validator(
        "issued_at",
        "expires_at",
        "confirmed_at",
        "consumed_at",
    )
    @classmethod
    def validate_timestamp(
        cls,
        value: datetime | None,
    ) -> datetime | None:

        if value is None:
            return None

        if value.utcoffset() != timedelta(0):
            raise ValueError(
                "Timestamp must be timezone-aware UTC."
            )

        return value

    @model_validator(mode="after")
    def validate_lifecycle(self) -> Self:

        if self.expires_at <= self.issued_at:
            raise ValueError(
                "Expiration must follow issuance."
            )

        if self.confirmed_at is not None:

            if not (
                self.issued_at
                <= self.confirmed_at
                < self.expires_at
            ):
                raise ValueError(
                    "Confirmation timestamp is invalid."
                )

        if self.consumed_at is not None:

            if self.confirmed_at is None:
                raise ValueError(
                    "Unconfirmed evidence cannot be consumed."
                )

            if not (
                self.confirmed_at
                <= self.consumed_at
                < self.expires_at
            ):
                raise ValueError(
                    "Consumption timestamp is invalid."
                )

        return self


class TransactionSafetyContext(ConfirmationModel):

    authenticated_customer_id: UUID

    transfer: TransferSnapshot

    evaluated_at: datetime

    ownership_verified: bool

    transaction_validated: bool

    fraud_validated: bool

    requires_human_review: bool

    human_review_approved: bool

    confirmation: ConfirmationEvidence | None = None

    @field_validator("authenticated_customer_id")
    @classmethod
    def validate_customer_id(
        cls,
        value: UUID,
    ) -> UUID:

        if value.int == 0:
            raise ValueError("Invalid customer ID.")

        return value

    @field_validator("evaluated_at")
    @classmethod
    def validate_evaluation_time(
        cls,
        value: datetime,
    ) -> datetime:

        if value.utcoffset() != timedelta(0):
            raise ValueError(
                "Evaluation timestamp must be UTC."
            )

        return value