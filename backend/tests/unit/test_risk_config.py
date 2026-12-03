from dataclasses import FrozenInstanceError, replace
from decimal import Decimal

import pytest

from app.fraud.risk_config import (
    RiskConfig,
    DEFAULT_RISK_CONFIG
)


pytestmark = pytest.mark.unit


# --------------------------------------------------
# Default configuration
# --------------------------------------------------

def test_default_configuration():

    assert DEFAULT_RISK_CONFIG == RiskConfig()


def test_default_rule_version():

    assert DEFAULT_RISK_CONFIG.rule_version == "1.0.0"


def test_default_risk_thresholds():

    config = DEFAULT_RISK_CONFIG

    assert config.max_risk_score == 100
    assert config.medium_risk_threshold == 30
    assert config.high_risk_threshold == 70


def test_default_amount_thresholds():

    config = DEFAULT_RISK_CONFIG

    assert config.high_amount_threshold == Decimal("50000.00")

    assert config.very_high_amount_threshold == Decimal("100000.00")


def test_default_balance_utilization():

    assert (
        DEFAULT_RISK_CONFIG.balance_utilization_threshold
        == Decimal("0.80")
    )


def test_default_time_windows():

    config = DEFAULT_RISK_CONFIG

    assert config.new_beneficiary_hours == 24
    assert config.velocity_window_minutes == 10
    assert config.daily_window_hours == 24
    assert config.history_window_days == 30
    assert config.failed_transfer_window_hours == 24


def test_default_transaction_thresholds():

    config = DEFAULT_RISK_CONFIG

    assert config.velocity_transaction_threshold == 3
    assert config.daily_transaction_threshold == 10
    assert config.minimum_history_transactions == 5
    assert config.failed_transfer_threshold == 3

    assert config.unusual_amount_multiplier == Decimal("3.00")


def test_default_rule_weights():

    config = DEFAULT_RISK_CONFIG

    assert config.high_amount_points == 25
    assert config.very_high_amount_points == 40
    assert config.balance_utilization_points == 20
    assert config.new_beneficiary_points == 15
    assert config.velocity_points == 25
    assert config.daily_frequency_points == 20
    assert config.unusual_amount_points == 20
    assert config.failed_transfer_points == 20
    assert config.first_time_recipient_points == 10


# --------------------------------------------------
# Immutability
# --------------------------------------------------

def test_configuration_is_immutable():

    config = RiskConfig()

    with pytest.raises(FrozenInstanceError):

        config.high_amount_points = 50


def test_configuration_uses_slots():

    config = RiskConfig()

    assert not hasattr(config, "__dict__")


def test_valid_custom_configuration():

    config = replace(
        DEFAULT_RISK_CONFIG,
        rule_version="1.1.0",
        medium_risk_threshold=35,
        high_risk_threshold=75,
        high_amount_threshold=Decimal("60000.00")
    )

    assert config.rule_version == "1.1.0"
    assert config.medium_risk_threshold == 35
    assert config.high_risk_threshold == 75

    assert config.high_amount_threshold == Decimal("60000.00")

    assert DEFAULT_RISK_CONFIG.rule_version == "1.0.0"

    assert (
        DEFAULT_RISK_CONFIG.high_amount_threshold
        == Decimal("50000.00")
    )


# --------------------------------------------------
# Rule version validation
# --------------------------------------------------

@pytest.mark.parametrize(
    "version",
    [
        "",
        "1",
        "1.0",
        "v1.0.0",
        "1.0.0-beta",
        "01.0.0",
        "1.0.0 ",
        None,
        100,
        "12345678901234567890.0.0"
    ]
)
def test_invalid_rule_version(version):

    with pytest.raises(
        ValueError,
        match="Invalid fraud rule version"
    ):

        RiskConfig(rule_version=version)


# --------------------------------------------------
# Risk classification validation
# --------------------------------------------------

@pytest.mark.parametrize(
    "value",
    [0, 99, 101, -100, True, 100.0, "100"]
)
def test_invalid_max_risk_score(value):

    with pytest.raises(ValueError):

        RiskConfig(max_risk_score=value)


@pytest.mark.parametrize(
    "changes",
    [
        {"medium_risk_threshold": 0},
        {"medium_risk_threshold": -1},
        {"medium_risk_threshold": 70},
        {"medium_risk_threshold": 80},
        {"high_risk_threshold": 101},
        {"high_risk_threshold": 20},
        {"medium_risk_threshold": True},
        {"high_risk_threshold": 70.0},
        {"high_risk_threshold": "70"}
    ]
)
def test_invalid_classification_thresholds(changes):

    with pytest.raises(ValueError):

        RiskConfig(**changes)


# --------------------------------------------------
# Decimal validation
# --------------------------------------------------

@pytest.mark.parametrize(
    "field",
    [
        "high_amount_threshold",
        "very_high_amount_threshold",
        "balance_utilization_threshold",
        "unusual_amount_multiplier"
    ]
)
@pytest.mark.parametrize(
    "value",
    [
        Decimal("0"),
        Decimal("-1"),
        Decimal("NaN"),
        Decimal("Infinity"),
        Decimal("-Infinity"),
        1.5,
        100,
        True,
        "50000.00",
        None
    ]
)
def test_invalid_decimal_configuration(field, value):

    with pytest.raises(ValueError):

        RiskConfig(**{field: value})


@pytest.mark.parametrize(
    "value",
    [
        Decimal("100000.00"),
        Decimal("150000.00")
    ]
)
def test_invalid_amount_threshold_order(value):

    with pytest.raises(ValueError):

        RiskConfig(high_amount_threshold=value)


def test_invalid_balance_utilization():

    with pytest.raises(ValueError):

        RiskConfig(
            balance_utilization_threshold=Decimal("1.01")
        )


def test_full_balance_utilization_allowed():

    config = RiskConfig(
        balance_utilization_threshold=Decimal("1.00")
    )

    assert config.balance_utilization_threshold == Decimal("1.00")


@pytest.mark.parametrize(
    "value",
    [
        Decimal("0.50"),
        Decimal("1.00")
    ]
)
def test_invalid_history_multiplier(value):

    with pytest.raises(ValueError):

        RiskConfig(unusual_amount_multiplier=value)


# --------------------------------------------------
# Time window and count validation
# --------------------------------------------------

@pytest.mark.parametrize(
    "field",
    [
        "new_beneficiary_hours",
        "velocity_window_minutes",
        "velocity_transaction_threshold",
        "daily_window_hours",
        "daily_transaction_threshold",
        "history_window_days",
        "minimum_history_transactions",
        "failed_transfer_window_hours",
        "failed_transfer_threshold"
    ]
)
@pytest.mark.parametrize(
    "value",
    [0, -1, True, 1.5, "10"]
)
def test_invalid_positive_integer(field, value):

    with pytest.raises(ValueError):

        RiskConfig(**{field: value})


# --------------------------------------------------
# Rule weight validation
# --------------------------------------------------

@pytest.mark.parametrize(
    "field",
    [
        "high_amount_points",
        "very_high_amount_points",
        "balance_utilization_points",
        "new_beneficiary_points",
        "velocity_points",
        "daily_frequency_points",
        "unusual_amount_points",
        "failed_transfer_points",
        "first_time_recipient_points"
    ]
)
@pytest.mark.parametrize(
    "value",
    [0, -1, 101, True, 25.5, "25"]
)
def test_invalid_rule_weight(field, value):

    with pytest.raises(ValueError):

        RiskConfig(**{field: value})


@pytest.mark.parametrize(
    "value",
    [20, 25]
)
def test_invalid_amount_weight_order(value):

    with pytest.raises(ValueError):

        RiskConfig(very_high_amount_points=value)


@pytest.mark.parametrize(
    "value",
    [1, 100]
)
def test_valid_rule_weight_boundaries(value):

    config = RiskConfig(
        first_time_recipient_points=value
    )

    assert config.first_time_recipient_points == value