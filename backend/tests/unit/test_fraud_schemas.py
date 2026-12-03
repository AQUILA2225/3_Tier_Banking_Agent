from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest

from pydantic import ValidationError

from app.models import RiskLevel

from app.schemas.fraud import (
    RiskRuleId,
    RiskFactor,
    RiskContext,
    RiskAssessmentResult,
    FraudAssessmentResponse
)


pytestmark = pytest.mark.unit

NOW = datetime(
    2026, 12, 3, 12, 0,
    tzinfo=timezone.utc
)


# --------------------------------------------------
# Test fixtures
# --------------------------------------------------

@pytest.fixture
def factor_data():

    return {
        "rule_id": "FR001",
        "name": "HIGH_TRANSACTION_AMOUNT",
        "points": 25,
        "reason": "Transaction amount exceeds threshold."
    }


@pytest.fixture
def context_data():

    return {
        "transaction_id": uuid4(),
        "user_id": uuid4(),
        "source_account_id": uuid4(),
        "destination_account_id": uuid4(),
        "beneficiary_id": uuid4(),
        "amount": Decimal("50000.00"),
        "source_balance": Decimal("100000.00"),
        "beneficiary_created_at": NOW - timedelta(days=2),
        "evaluated_at": NOW,
        "recent_attempt_count": 2,
        "daily_attempt_count": 5,
        "failed_attempt_count": 1,
        "historical_completed_count": 5,
        "historical_average_amount": Decimal("15000.00"),
        "has_previous_completed_transfer": True
    }


@pytest.fixture
def assessment_data(factor_data):

    return {
        "risk_score": 25,
        "risk_level": "LOW",
        "risk_factors": [factor_data],
        "rule_version": "1.0.0"
    }


# --------------------------------------------------
# Risk factor validation
# --------------------------------------------------

def test_valid_risk_factor(factor_data):

    factor = RiskFactor(**factor_data)

    assert factor.rule_id == (
        RiskRuleId.HIGH_TRANSACTION_AMOUNT
    )

    assert factor.points == 25


@pytest.mark.parametrize(
    "rule_id",
    [f"FR{i:03d}" for i in range(1, 10)]
)
def test_supported_rule_identifiers(
    factor_data,
    rule_id
):

    factor = RiskFactor(
        **{**factor_data, "rule_id": rule_id}
    )

    assert factor.rule_id.value == rule_id


@pytest.mark.parametrize(
    "rule_id",
    ["FR000", "FR010", "UNKNOWN", "", None]
)
def test_invalid_rule_identifier(
    factor_data,
    rule_id
):

    with pytest.raises(ValidationError):

        RiskFactor(
            **{**factor_data, "rule_id": rule_id}
        )


@pytest.mark.parametrize(
    "points",
    [0, -1, 101, True, 25.0, "25", None]
)
def test_invalid_risk_points(
    factor_data,
    points
):

    with pytest.raises(ValidationError):

        RiskFactor(
            **{**factor_data, "points": points}
        )


@pytest.mark.parametrize(
    "name",
    ["", "lowercase", "INVALID NAME", "A" * 101]
)
def test_invalid_factor_name(
    factor_data,
    name
):

    with pytest.raises(ValidationError):

        RiskFactor(
            **{**factor_data, "name": name}
        )


@pytest.mark.parametrize(
    "reason",
    ["", "   ", "Invalid\nreason", "A" * 256, 123]
)
def test_invalid_risk_reason(
    factor_data,
    reason
):

    with pytest.raises(ValidationError):

        RiskFactor(
            **{**factor_data, "reason": reason}
        )


def test_reason_whitespace_normalization(factor_data):

    factor = RiskFactor(
        **{
            **factor_data,
            "reason": "  Suspicious transaction.  "
        }
    )

    assert factor.reason == "Suspicious transaction."


def test_risk_factor_immutable(factor_data):

    factor = RiskFactor(**factor_data)

    with pytest.raises(ValidationError):

        factor.points = 50


def test_risk_factor_rejects_extra_fields(factor_data):

    with pytest.raises(ValidationError):

        RiskFactor(
            **factor_data,
            password="sensitive-value"
        )


# --------------------------------------------------
# Risk context validation
# --------------------------------------------------

def test_valid_risk_context(context_data):

    context = RiskContext(**context_data)

    assert context.amount == Decimal("50000.00")

    assert context.source_balance == Decimal("100000.00")


def test_context_without_history(context_data):

    context = RiskContext(
        **{
            **context_data,
            "historical_completed_count": 0,
            "historical_average_amount": None,
            "has_previous_completed_transfer": False
        }
    )

    assert context.historical_completed_count == 0

    assert context.historical_average_amount is None


def test_zero_source_balance_allowed(context_data):

    context = RiskContext(
        **{
            **context_data,
            "source_balance": Decimal("0.00")
        }
    )

    assert context.source_balance == Decimal("0.00")


def test_fractional_historical_average(context_data):

    context = RiskContext(
        **{
            **context_data,
            "historical_average_amount": Decimal(
                "1234.567891"
            )
        }
    )

    assert context.historical_average_amount == Decimal(
        "1234.567891"
    )


@pytest.mark.parametrize(
    "field",
    [
        "transaction_id",
        "user_id",
        "source_account_id",
        "destination_account_id",
        "beneficiary_id"
    ]
)
def test_zero_uuid_rejected(context_data, field):

    with pytest.raises(ValidationError):

        RiskContext(
            **{
                **context_data,
                field: UUID(int=0)
            }
        )


@pytest.mark.parametrize(
    "field",
    [
        "recent_attempt_count",
        "daily_attempt_count",
        "failed_attempt_count",
        "historical_completed_count"
    ]
)
@pytest.mark.parametrize(
    "value",
    [-1, True, 1.5, "3", None]
)
def test_invalid_transaction_counts(
    context_data,
    field,
    value
):

    with pytest.raises(ValidationError):

        RiskContext(
            **{**context_data, field: value}
        )


@pytest.mark.parametrize(
    "value",
    [
        Decimal("-1"),
        Decimal("NaN"),
        Decimal("Infinity"),
        Decimal("1.001"),
        Decimal("10000000000000000.00"),
        100.0,
        True,
        "100.00"
    ]
)
def test_invalid_source_balance(
    context_data,
    value
):

    with pytest.raises(ValidationError):

        RiskContext(
            **{
                **context_data,
                "source_balance": value
            }
        )


@pytest.mark.parametrize(
    "value",
    [
        Decimal("0"),
        Decimal("-1"),
        Decimal("NaN"),
        Decimal("Infinity"),
        100.0,
        True,
        "100.00"
    ]
)
def test_invalid_historical_average(
    context_data,
    value
):

    with pytest.raises(ValidationError):

        RiskContext(
            **{
                **context_data,
                "historical_average_amount": value
            }
        )


@pytest.mark.parametrize(
    "amount",
    ["0", "-1", "10.001", 100.50, True, "NaN"]
)
def test_invalid_transfer_amount(
    context_data,
    amount
):

    with pytest.raises(ValidationError):

        RiskContext(
            **{**context_data, "amount": amount}
        )


@pytest.mark.parametrize(
    "field",
    ["beneficiary_created_at", "evaluated_at"]
)
@pytest.mark.parametrize(
    "value",
    [
        NOW.replace(tzinfo=None),
        NOW.astimezone(
            timezone(timedelta(hours=5, minutes=30))
        )
    ]
)
def test_non_utc_timestamps(
    context_data,
    field,
    value
):

    with pytest.raises(ValidationError):

        RiskContext(
            **{**context_data, field: value}
        )


def test_future_beneficiary_rejected(context_data):

    with pytest.raises(ValidationError):

        RiskContext(
            **{
                **context_data,
                "beneficiary_created_at": (
                    NOW + timedelta(seconds=1)
                )
            }
        )


def test_same_source_and_destination(context_data):

    with pytest.raises(ValidationError):

        RiskContext(
            **{
                **context_data,
                "destination_account_id": (
                    context_data["source_account_id"]
                )
            }
        )


def test_average_without_history(context_data):

    with pytest.raises(ValidationError):

        RiskContext(
            **{
                **context_data,
                "historical_completed_count": 0
            }
        )


def test_history_without_average(context_data):

    with pytest.raises(ValidationError):

        RiskContext(
            **{
                **context_data,
                "historical_average_amount": None
            }
        )


@pytest.mark.parametrize(
    "value",
    [1, 0, "true", "false", None]
)
def test_invalid_previous_transfer_flag(
    context_data,
    value
):

    with pytest.raises(ValidationError):

        RiskContext(
            **{
                **context_data,
                "has_previous_completed_transfer": value
            }
        )


def test_context_immutable(context_data):

    context = RiskContext(**context_data)

    with pytest.raises(ValidationError):

        context.recent_attempt_count = 100


def test_context_rejects_extra_fields(context_data):

    with pytest.raises(ValidationError):

        RiskContext(
            **context_data,
            risk_score=0
        )


# --------------------------------------------------
# Assessment result validation
# --------------------------------------------------

def test_valid_assessment(assessment_data):

    result = RiskAssessmentResult(
        **assessment_data
    )

    assert result.risk_score == 25

    assert result.risk_level == RiskLevel.LOW

    assert isinstance(result.risk_factors, tuple)


def test_empty_assessment():

    result = RiskAssessmentResult(
        risk_score=0,
        risk_level="LOW",
        risk_factors=[],
        rule_version="1.0.0"
    )

    assert result.risk_score == 0

    assert result.risk_factors == ()


@pytest.mark.parametrize(
    "score",
    [-1, 101, True, 25.0, "25", None]
)
def test_invalid_risk_score(
    assessment_data,
    score
):

    with pytest.raises(ValidationError):

        RiskAssessmentResult(
            **{
                **assessment_data,
                "risk_score": score
            }
        )


@pytest.mark.parametrize(
    "level",
    ["UNKNOWN", "low", "", None]
)
def test_invalid_risk_level(
    assessment_data,
    level
):

    with pytest.raises(ValidationError):

        RiskAssessmentResult(
            **{
                **assessment_data,
                "risk_level": level
            }
        )


@pytest.mark.parametrize(
    "version",
    ["1", "v1.0.0", "01.0.0", "1.0.0-beta", ""]
)
def test_invalid_rule_version(
    assessment_data,
    version
):

    with pytest.raises(ValidationError):

        RiskAssessmentResult(
            **{
                **assessment_data,
                "rule_version": version
            }
        )


@pytest.mark.parametrize(
    "score",
    [0, 24, 26, 100]
)
def test_score_factor_mismatch(
    assessment_data,
    score
):

    with pytest.raises(
        ValidationError,
        match="Risk score does not match"
    ):

        RiskAssessmentResult(
            **{
                **assessment_data,
                "risk_score": score
            }
        )


def test_duplicate_risk_factors(
    assessment_data,
    factor_data
):

    with pytest.raises(
        ValidationError,
        match="Duplicate risk rules"
    ):

        RiskAssessmentResult(
            **{
                **assessment_data,
                "risk_score": 50,
                "risk_factors": [
                    factor_data,
                    factor_data
                ]
            }
        )


def test_mutually_exclusive_amount_rules(
    assessment_data,
    factor_data
):

    second = {
        **factor_data,
        "rule_id": "FR002",
        "name": "VERY_HIGH_TRANSACTION_AMOUNT",
        "points": 40
    }

    with pytest.raises(
        ValidationError,
        match="mutually exclusive"
    ):

        RiskAssessmentResult(
            **{
                **assessment_data,
                "risk_score": 65,
                "risk_factors": [
                    factor_data,
                    second
                ]
            }
        )


def test_risk_score_cap(
    assessment_data,
    factor_data
):

    factors = [
        {
            **factor_data,
            "rule_id": "FR002",
            "name": "VERY_HIGH_TRANSACTION_AMOUNT",
            "points": 40
        },
        {
            **factor_data,
            "rule_id": "FR003",
            "name": "HIGH_BALANCE_UTILIZATION",
            "points": 20
        },
        {
            **factor_data,
            "rule_id": "FR005",
            "name": "HIGH_TRANSACTION_VELOCITY",
            "points": 25
        },
        {
            **factor_data,
            "rule_id": "FR006",
            "name": "HIGH_DAILY_FREQUENCY",
            "points": 20
        }
    ]

    result = RiskAssessmentResult(
        **{
            **assessment_data,
            "risk_score": 100,
            "risk_level": "HIGH",
            "risk_factors": factors
        }
    )

    assert sum(
        factor.points
        for factor in result.risk_factors
    ) == 105

    assert result.risk_score == 100


def test_assessment_immutable(assessment_data):

    result = RiskAssessmentResult(
        **assessment_data
    )

    with pytest.raises(ValidationError):

        result.risk_score = 100


def test_assessment_rejects_extra_fields(
    assessment_data
):

    with pytest.raises(ValidationError):

        RiskAssessmentResult(
            **assessment_data,
            approved=True
        )


def test_assessment_json_serialization(
    assessment_data
):

    result = RiskAssessmentResult(
        **assessment_data
    )

    data = result.model_dump(mode="json")

    assert data["risk_level"] == "LOW"

    assert isinstance(data["risk_factors"], list)

    assert data["risk_factors"][0]["rule_id"] == "FR001"

    assert data["risk_factors"][0]["points"] == 25


# --------------------------------------------------
# Persisted assessment response
# --------------------------------------------------

@pytest.fixture
def response_data(assessment_data):

    return {
        **assessment_data,
        "id": uuid4(),
        "transaction_id": uuid4(),
        "created_at": NOW
    }


def test_valid_assessment_response(response_data):

    response = FraudAssessmentResponse(
        **response_data
    )

    assert response.id == response_data["id"]

    assert response.transaction_id == (
        response_data["transaction_id"]
    )

    assert response.risk_score == 25


def test_response_from_database_attributes(
    response_data
):

    record = SimpleNamespace(
        **response_data,
        internal_secret="not-exposed"
    )

    response = FraudAssessmentResponse.model_validate(
        record
    )

    data = response.model_dump(mode="json")

    assert data["id"] == str(response_data["id"])

    assert data["risk_level"] == "LOW"

    assert "internal_secret" not in data


@pytest.mark.parametrize(
    "field",
    ["id", "transaction_id"]
)
def test_response_zero_uuid(
    response_data,
    field
):

    with pytest.raises(ValidationError):

        FraudAssessmentResponse(
            **{
                **response_data,
                field: UUID(int=0)
            }
        )


def test_response_naive_timestamp(response_data):

    with pytest.raises(ValidationError):

        FraudAssessmentResponse(
            **{
                **response_data,
                "created_at": NOW.replace(tzinfo=None)
            }
        )


def test_response_immutable(response_data):

    response = FraudAssessmentResponse(
        **response_data
    )

    with pytest.raises(ValidationError):

        response.risk_score = 100