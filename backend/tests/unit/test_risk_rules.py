from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import uuid4

import pytest

from app.fraud.risk_config import DEFAULT_RISK_CONFIG

from app.fraud.risk_rules import (
    check_high_amount,
    check_very_high_amount,
    check_balance_utilization,
    check_new_beneficiary,
    check_transaction_velocity,
    check_daily_frequency,
    check_unusual_amount,
    check_failed_transfers,
    check_first_time_recipient
)

from app.schemas.fraud import RiskContext


pytestmark = pytest.mark.unit

NOW = datetime(
    2026, 12, 3, 12, 0,
    tzinfo=timezone.utc
)


@pytest.fixture
def context_factory():

    def factory(**changes):

        data = {
            "transaction_id": uuid4(),
            "user_id": uuid4(),
            "source_account_id": uuid4(),
            "destination_account_id": uuid4(),
            "beneficiary_id": uuid4(),
            "amount": Decimal("10000.00"),
            "source_balance": Decimal("200000.00"),
            "beneficiary_created_at": NOW - timedelta(days=2),
            "evaluated_at": NOW,
            "recent_attempt_count": 0,
            "daily_attempt_count": 0,
            "failed_attempt_count": 0,
            "historical_completed_count": 5,
            "historical_average_amount": Decimal("10000.00"),
            "has_previous_completed_transfer": True
        }

        data.update(changes)

        return RiskContext(**data)

    return factory


# --------------------------------------------------
# FR001 and FR002: Amount boundaries
# --------------------------------------------------

@pytest.mark.parametrize(
    "amount, expected_high, expected_very_high",
    [
        ("49999.99", False, False),
        ("50000.00", True, False),
        ("50000.01", True, False),
        ("99999.99", True, False),
        ("100000.00", False, True),
        ("100000.01", False, True)
    ]
)
def test_amount_rules(
    context_factory,
    amount,
    expected_high,
    expected_very_high
):

    context = context_factory(
        amount=Decimal(amount)
    )

    high = check_high_amount(context)
    very_high = check_very_high_amount(context)

    assert (high is not None) == expected_high
    assert (very_high is not None) == expected_very_high

    assert not (
        high is not None
        and very_high is not None
    )

    if high is not None:

        assert high.rule_id.value == "FR001"
        assert high.points == 25

    if very_high is not None:

        assert very_high.rule_id.value == "FR002"
        assert very_high.points == 40


# --------------------------------------------------
# FR003: Balance utilization
# --------------------------------------------------

@pytest.mark.parametrize(
    "amount, balance, expected",
    [
        ("79999.99", "100000.00", False),
        ("80000.00", "100000.00", True),
        ("80000.01", "100000.00", True),
        ("100.00", "0.00", True)
    ]
)
def test_balance_utilization(
    context_factory,
    amount,
    balance,
    expected
):

    context = context_factory(
        amount=Decimal(amount),
        source_balance=Decimal(balance)
    )

    result = check_balance_utilization(context)

    assert (result is not None) == expected

    if result is not None:

        assert result.rule_id.value == "FR003"
        assert result.points == 20


# --------------------------------------------------
# FR004: Beneficiary age
# --------------------------------------------------

@pytest.mark.parametrize(
    "age, expected",
    [
        (timedelta(seconds=0), True),
        (timedelta(hours=24) - timedelta(microseconds=1), True),
        (timedelta(hours=24), False),
        (timedelta(hours=24) + timedelta(microseconds=1), False)
    ]
)
def test_new_beneficiary(
    context_factory,
    age,
    expected
):

    context = context_factory(
        beneficiary_created_at=NOW - age
    )

    result = check_new_beneficiary(context)

    assert (result is not None) == expected

    if result is not None:

        assert result.rule_id.value == "FR004"
        assert result.points == 15


# --------------------------------------------------
# FR005, FR006 and FR008: Count-based rules
# --------------------------------------------------

@pytest.mark.parametrize(
    "rule, field, threshold, rule_id, points",
    [
        (
            check_transaction_velocity,
            "recent_attempt_count",
            3,
            "FR005",
            25
        ),
        (
            check_daily_frequency,
            "daily_attempt_count",
            10,
            "FR006",
            20
        ),
        (
            check_failed_transfers,
            "failed_attempt_count",
            3,
            "FR008",
            20
        )
    ]
)
@pytest.mark.parametrize(
    "difference",
    [-1, 0, 1]
)
def test_count_based_rules(
    context_factory,
    rule,
    field,
    threshold,
    rule_id,
    points,
    difference
):

    context = context_factory(
        **{field: threshold + difference}
    )

    result = rule(context)

    assert (result is not None) == (difference >= 0)

    if result is not None:

        assert result.rule_id.value == rule_id
        assert result.points == points


# --------------------------------------------------
# FR007: Unusual transaction amount
# --------------------------------------------------

@pytest.mark.parametrize(
    "count, average, amount, expected",
    [
        (0, None, "100000.00", False),
        (4, "10000.00", "100000.00", False),
        (5, "10000.00", "29999.99", False),
        (5, "10000.00", "30000.00", True),
        (5, "10000.00", "30000.01", True)
    ]
)
def test_unusual_amount(
    context_factory,
    count,
    average,
    amount,
    expected
):

    context = context_factory(
        historical_completed_count=count,
        historical_average_amount=(
            Decimal(average)
            if average is not None
            else None
        ),
        amount=Decimal(amount)
    )

    result = check_unusual_amount(context)

    assert (result is not None) == expected

    if result is not None:

        assert result.rule_id.value == "FR007"
        assert result.points == 20


# --------------------------------------------------
# FR009: First-time recipient
# --------------------------------------------------

@pytest.mark.parametrize(
    "previous_transfer",
    [True, False]
)
def test_first_time_recipient(
    context_factory,
    previous_transfer
):

    context = context_factory(
        has_previous_completed_transfer=previous_transfer
    )

    result = check_first_time_recipient(context)

    assert (result is not None) == (not previous_transfer)

    if result is not None:

        assert result.rule_id.value == "FR009"
        assert result.points == 10


# --------------------------------------------------
# Configurable rule weights
# --------------------------------------------------

@pytest.mark.parametrize(
    "rule, weight_field, changes",
    [
        (
            check_high_amount,
            "high_amount_points",
            {"amount": Decimal("50000.00")}
        ),
        (
            check_very_high_amount,
            "very_high_amount_points",
            {"amount": Decimal("100000.00")}
        ),
        (
            check_balance_utilization,
            "balance_utilization_points",
            {"amount": Decimal("160000.00")}
        ),
        (
            check_new_beneficiary,
            "new_beneficiary_points",
            {"beneficiary_created_at": NOW}
        ),
        (
            check_transaction_velocity,
            "velocity_points",
            {"recent_attempt_count": 3}
        ),
        (
            check_daily_frequency,
            "daily_frequency_points",
            {"daily_attempt_count": 10}
        ),
        (
            check_unusual_amount,
            "unusual_amount_points",
            {"amount": Decimal("30000.00")}
        ),
        (
            check_failed_transfers,
            "failed_transfer_points",
            {"failed_attempt_count": 3}
        ),
        (
            check_first_time_recipient,
            "first_time_recipient_points",
            {"has_previous_completed_transfer": False}
        )
    ]
)
def test_custom_rule_weights(
    context_factory,
    rule,
    weight_field,
    changes
):

    custom_weight = (
        getattr(DEFAULT_RISK_CONFIG, weight_field)
        + 1
    )

    config = replace(
        DEFAULT_RISK_CONFIG,
        rule_version="1.1.0",
        **{weight_field: custom_weight}
    )

    context = context_factory(**changes)

    result = rule(context, config)

    assert result is not None
    assert result.points == custom_weight
    assert result.reason
    assert result.name


# --------------------------------------------------
# Custom threshold verification
# --------------------------------------------------

def test_custom_amount_threshold(context_factory):

    config = replace(
        DEFAULT_RISK_CONFIG,
        rule_version="1.1.0",
        high_amount_threshold=Decimal("60000.00")
    )

    context = context_factory(
        amount=Decimal("50000.00")
    )

    assert check_high_amount(context) is not None

    assert check_high_amount(
        context,
        config
    ) is None


# --------------------------------------------------
# Deterministic evaluation
# --------------------------------------------------

def test_deterministic_rule_evaluation(context_factory):

    context = context_factory(
        amount=Decimal("100000.00"),
        source_balance=Decimal("100000.00"),
        beneficiary_created_at=NOW,
        recent_attempt_count=3,
        daily_attempt_count=10,
        failed_attempt_count=3,
        has_previous_completed_transfer=False
    )

    rules = (
        check_high_amount,
        check_very_high_amount,
        check_balance_utilization,
        check_new_beneficiary,
        check_transaction_velocity,
        check_daily_frequency,
        check_unusual_amount,
        check_failed_transfers,
        check_first_time_recipient
    )

    first = tuple(
        rule(context)
        for rule in rules
    )

    second = tuple(
        rule(context)
        for rule in rules
    )

    assert first == second

    assert sum(
        result is not None
        for result in first
    ) == 8