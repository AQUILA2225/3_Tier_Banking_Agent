from datetime import datetime, timedelta
from decimal import Decimal
from enum import Enum
from typing import Annotated, Self
from uuid import UUID
import re

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    field_validator,
    model_validator
)

from app.models import RiskLevel

from app.schemas.transaction import (
    TransferAmount,
    MAX_TRANSFER_AMOUNT
)


# --------------------------------------------------
# Supported fraud rule identifiers
# --------------------------------------------------

class RiskRuleId(str, Enum):

    HIGH_TRANSACTION_AMOUNT = "FR001"
    VERY_HIGH_TRANSACTION_AMOUNT = "FR002"
    HIGH_BALANCE_UTILIZATION = "FR003"
    NEW_BENEFICIARY = "FR004"
    HIGH_TRANSACTION_VELOCITY = "FR005"
    HIGH_DAILY_FREQUENCY = "FR006"
    UNUSUAL_TRANSACTION_AMOUNT = "FR007"
    REPEATED_FAILED_TRANSFERS = "FR008"
    FIRST_TIME_RECIPIENT = "FR009"


# --------------------------------------------------
# Shared validation types
# --------------------------------------------------

RiskScore = Annotated[
    int,
    Field(strict=True, ge=0, le=100)
]

RiskPoints = Annotated[
    int,
    Field(strict=True, ge=1, le=100)
]

TransactionCount = Annotated[
    int,
    Field(strict=True, ge=0)
]

RiskFactorName = Annotated[
    str,
    Field(
        strict=True,
        min_length=1,
        max_length=100,
        pattern=r"^[A-Z][A-Z0-9_]*$"
    )
]

RiskReason = Annotated[
    str,
    Field(
        strict=True,
        min_length=1,
        max_length=255
    )
]

RuleVersion = Annotated[
    str,
    Field(
        strict=True,
        min_length=5,
        max_length=20
    )
]


def require_decimal(value: object) -> Decimal:

    if not isinstance(value, Decimal):

        raise ValueError(
            "Value must be a Decimal."
        )

    if not value.is_finite():

        raise ValueError(
            "Value must be finite."
        )

    return value


BalanceAmount = Annotated[
    Decimal,
    BeforeValidator(require_decimal),
    Field(
        ge=Decimal("0.00"),
        le=MAX_TRANSFER_AMOUNT,
        max_digits=18,
        decimal_places=2,
        allow_inf_nan=False
    )
]

HistoricalAverage = Annotated[
    Decimal,
    BeforeValidator(require_decimal),
    Field(
        gt=Decimal("0.00"),
        le=MAX_TRANSFER_AMOUNT,
        allow_inf_nan=False
    )
]


def validate_utc_timestamp(
    value: datetime
) -> datetime:

    if value.utcoffset() != timedelta(0):

        raise ValueError(
            "Timestamp must be timezone-aware UTC."
        )

    return value


def validate_nonzero_uuid(value: UUID) -> UUID:

    if value.int == 0:

        raise ValueError(
            "UUID must not be zero."
        )

    return value


# --------------------------------------------------
# Individual triggered risk factor
# --------------------------------------------------

class RiskFactor(BaseModel):

    model_config = ConfigDict(
        frozen=True,
        extra="forbid",
        hide_input_in_errors=True
    )

    rule_id: RiskRuleId
    name: RiskFactorName
    points: RiskPoints
    reason: RiskReason

    @field_validator("reason")
    @classmethod
    def validate_reason(cls, value: str) -> str:

        value = value.strip()

        if not value or not value.isprintable():

            raise ValueError(
                "Risk reason must contain printable text."
            )

        return value


# --------------------------------------------------
# Internal risk evaluation context
# --------------------------------------------------

class RiskContext(BaseModel):

    model_config = ConfigDict(
        frozen=True,
        extra="forbid",
        hide_input_in_errors=True
    )

    transaction_id: UUID
    user_id: UUID
    source_account_id: UUID
    destination_account_id: UUID
    beneficiary_id: UUID

    amount: TransferAmount
    source_balance: BalanceAmount

    beneficiary_created_at: datetime
    evaluated_at: datetime

    recent_attempt_count: TransactionCount
    daily_attempt_count: TransactionCount
    failed_attempt_count: TransactionCount

    historical_completed_count: TransactionCount

    historical_average_amount: (
        HistoricalAverage | None
    )

    has_previous_completed_transfer: Annotated[
        bool,
        Field(strict=True)
    ]

    @field_validator(
        "transaction_id",
        "user_id",
        "source_account_id",
        "destination_account_id",
        "beneficiary_id"
    )
    @classmethod
    def validate_identifiers(
        cls,
        value: UUID
    ) -> UUID:

        return validate_nonzero_uuid(value)

    @field_validator(
        "beneficiary_created_at",
        "evaluated_at"
    )
    @classmethod
    def validate_timestamps(
        cls,
        value: datetime
    ) -> datetime:

        return validate_utc_timestamp(value)

    @model_validator(mode="after")
    def validate_context(self) -> Self:

        if (
            self.source_account_id
            == self.destination_account_id
        ):

            raise ValueError(
                "Source and destination must differ."
            )

        if (
            self.beneficiary_created_at
            > self.evaluated_at
        ):

            raise ValueError(
                "Beneficiary creation cannot be in the future."
            )

        if (
            self.historical_completed_count == 0
            and self.historical_average_amount is not None
        ):

            raise ValueError(
                "Historical average requires completed transfers."
            )

        if (
            self.historical_completed_count > 0
            and self.historical_average_amount is None
        ):

            raise ValueError(
                "Historical average is required."
            )

        return self


# --------------------------------------------------
# Fraud assessment result
# --------------------------------------------------

class RiskAssessmentResult(BaseModel):

    model_config = ConfigDict(
        frozen=True,
        extra="forbid",
        hide_input_in_errors=True
    )

    risk_score: RiskScore
    risk_level: RiskLevel

    risk_factors: Annotated[
        tuple[RiskFactor, ...],
        Field(max_length=9)
    ]

    rule_version: RuleVersion

    @field_validator("rule_version")
    @classmethod
    def validate_rule_version(
        cls,
        value: str
    ) -> str:

        if re.fullmatch(
            r"(0|[1-9][0-9]*)\."
            r"(0|[1-9][0-9]*)\."
            r"(0|[1-9][0-9]*)",
            value
        ) is None:

            raise ValueError(
                "Invalid fraud rule version."
            )

        return value

    @model_validator(mode="after")
    def validate_assessment(self) -> Self:

        rule_ids = [
            factor.rule_id
            for factor in self.risk_factors
        ]

        if len(rule_ids) != len(set(rule_ids)):

            raise ValueError(
                "Duplicate risk rules are not permitted."
            )

        if (
            RiskRuleId.HIGH_TRANSACTION_AMOUNT
            in rule_ids
            and
            RiskRuleId.VERY_HIGH_TRANSACTION_AMOUNT
            in rule_ids
        ):

            raise ValueError(
                "Amount risk rules are mutually exclusive."
            )

        expected_score = min(
            100,
            sum(
                factor.points
                for factor in self.risk_factors
            )
        )

        if self.risk_score != expected_score:

            raise ValueError(
                "Risk score does not match risk factors."
            )

        return self


# --------------------------------------------------
# Persisted fraud assessment response
# --------------------------------------------------

class FraudAssessmentResponse(RiskAssessmentResult):

    model_config = ConfigDict(
        from_attributes=True,
        frozen=True,
        extra="forbid",
        hide_input_in_errors=True
    )

    id: UUID
    transaction_id: UUID
    created_at: datetime

    @field_validator("id", "transaction_id")
    @classmethod
    def validate_identifiers(
        cls,
        value: UUID
    ) -> UUID:

        return validate_nonzero_uuid(value)

    @field_validator("created_at")
    @classmethod
    def validate_created_at(
        cls,
        value: datetime
    ) -> datetime:

        return validate_utc_timestamp(value)