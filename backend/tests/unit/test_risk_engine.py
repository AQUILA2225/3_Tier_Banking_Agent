from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import uuid4

import pytest

from pydantic import ValidationError

from app.fraud import risk_engine

from app.fraud.risk_config import DEFAULT_RISK_CONFIG

from app.fraud.risk_engine import (
    RiskScoringEngine,
    RISK_RULES
)

from app.models import RiskLevel

from app.schemas.fraud import (
    RiskContext,
    RiskFactor,
    RiskAssessmentResult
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
def engine():

    return RiskScoringEngine()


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
# Engine initialization
# --------------------------------------------------

def test_default_engine_configuration(engine):

    assert engine.config == DEFAULT_RISK_CONFIG


def test_all_rules_registered():

    assert len(RISK_RULES) == 9

    assert len(set(RISK_RULES)) == 9

    assert all(
        callable(rule)
        for rule in RISK_RULES
    )


@pytest.mark.parametrize(
    "config",
    [None, {}, "invalid", 100]
)
def test_invalid_engine_configuration(config):

    with pytest.raises(TypeError):

        RiskScoringEngine(config)


@pytest.mark.parametrize(
    "context",
    [None, {}, "invalid", 100]
)
def test_invalid_risk_context(engine, context):

    with pytest.raises(TypeError):

        engine.evaluate(context)


# --------------------------------------------------
# Zero-risk assessment
# --------------------------------------------------

def test_zero_risk_assessment(
    engine,
    context_factory
):

    result = engine.evaluate(
        context_factory()
    )

    assert isinstance(
        result,
        RiskAssessmentResult
    )

    assert result.risk_score == 0

    assert result.risk_level == RiskLevel.LOW

    assert result.risk_factors == ()

    assert result.rule_version == "1.0.0"


# --------------------------------------------------
# Individual rule evaluation
# --------------------------------------------------

@pytest.mark.parametrize(
    "changes, rule_id, points",
    [
        (
            {
                "amount": Decimal("50000.00"),
                "historical_average_amount": Decimal("50000.00")
            },
            "FR001",
            25
        ),
        (
            {
                "amount": Decimal("100000.00"),
                "historical_average_amount": Decimal("50000.00")
            },
            "FR002",
            40
        ),
        (
            {"source_balance": Decimal("12500.00")},
            "FR003",
            20
        ),
        (
            {"beneficiary_created_at": NOW},
            "FR004",
            15
        ),
        (
            {
                "recent_attempt_count": 3,
                "daily_attempt_count": 3
            },
            "FR005",
            25
        ),
        (
            {"daily_attempt_count": 10},
            "FR006",
            20
        ),
        (
            {"amount": Decimal("30000.00")},
            "FR007",
            20
        ),
        (
            {
                "failed_attempt_count": 3,
                "daily_attempt_count": 3
            },
            "FR008",
            20
        ),
        (
            {"has_previous_completed_transfer": False},
            "FR009",
            10
        )
    ]
)
def test_individual_rule_evaluation(
    engine,
    context_factory,
    changes,
    rule_id,
    points
):

    result = engine.evaluate(
        context_factory(**changes)
    )

    assert len(result.risk_factors) == 1

    assert result.risk_factors[0].rule_id.value == rule_id

    assert result.risk_score == points

    expected_level = (
        RiskLevel.MEDIUM
        if points >= 30
        else RiskLevel.LOW
    )

    assert result.risk_level == expected_level


# --------------------------------------------------
# Risk classification boundaries
# --------------------------------------------------

@pytest.mark.parametrize(
    "score, expected",
    [
        (0, RiskLevel.LOW),
        (1, RiskLevel.LOW),
        (29, RiskLevel.LOW),
        (30, RiskLevel.MEDIUM),
        (31, RiskLevel.MEDIUM),
        (69, RiskLevel.MEDIUM),
        (70, RiskLevel.HIGH),
        (71, RiskLevel.HIGH),
        (100, RiskLevel.HIGH)
    ]
)
def test_risk_classification_boundaries(
    engine,
    score,
    expected
):

    assert engine._classify_score(
        score
    ) == expected


# --------------------------------------------------
# Multiple risk factors
# --------------------------------------------------

def test_medium_risk_assessment(
    engine,
    context_factory
):

    context = context_factory(
        source_balance=Decimal("12500.00"),
        beneficiary_created_at=NOW
    )

    result = engine.evaluate(context)

    assert result.risk_score == 35

    assert result.risk_level == RiskLevel.MEDIUM

    assert [
        factor.rule_id.value
        for factor in result.risk_factors
    ] == ["FR003", "FR004"]


def test_high_risk_assessment(
    engine,
    context_factory
):

    context = context_factory(
        source_balance=Decimal("12500.00"),
        beneficiary_created_at=NOW,
        recent_attempt_count=3,
        daily_attempt_count=3,
        has_previous_completed_transfer=False
    )

    result = engine.evaluate(context)

    assert result.risk_score == 70

    assert result.risk_level == RiskLevel.HIGH


def test_exact_maximum_score(
    engine,
    context_factory
):

    context = context_factory(
        amount=Decimal("100000.00"),
        source_balance=Decimal("100000.00"),
        historical_average_amount=Decimal("50000.00"),
        recent_attempt_count=3,
        daily_attempt_count=3,
        beneficiary_created_at=NOW
    )

    result = engine.evaluate(context)

    assert result.risk_score == 100

    assert sum(
        factor.points
        for factor in result.risk_factors
    ) == 100

    assert result.risk_level == RiskLevel.HIGH


def test_score_capped_at_100(
    engine,
    context_factory
):

    context = context_factory(
        amount=Decimal("100000.00"),
        source_balance=Decimal("100000.00"),
        beneficiary_created_at=NOW,
        recent_attempt_count=3,
        daily_attempt_count=10,
        failed_attempt_count=3,
        has_previous_completed_transfer=False
    )

    result = engine.evaluate(context)

    raw_score = sum(
        factor.points
        for factor in result.risk_factors
    )

    assert raw_score == 170

    assert result.risk_score == 100

    assert result.risk_level == RiskLevel.HIGH

    assert len(result.risk_factors) == 8


def test_amount_rules_mutually_exclusive(
    engine,
    context_factory
):

    context = context_factory(
        amount=Decimal("100000.00")
    )

    result = engine.evaluate(context)

    rule_ids = {
        factor.rule_id.value
        for factor in result.risk_factors
    }

    assert "FR001" not in rule_ids

    assert "FR002" in rule_ids


def test_risk_factor_ordering(
    engine,
    context_factory
):

    context = context_factory(
        amount=Decimal("100000.00"),
        source_balance=Decimal("100000.00"),
        beneficiary_created_at=NOW,
        recent_attempt_count=3,
        daily_attempt_count=10,
        failed_attempt_count=3,
        has_previous_completed_transfer=False
    )

    result = engine.evaluate(context)

    assert [
        factor.rule_id.value
        for factor in result.risk_factors
    ] == [
        "FR002",
        "FR003",
        "FR004",
        "FR005",
        "FR006",
        "FR007",
        "FR008",
        "FR009"
    ]


# --------------------------------------------------
# Custom risk configuration
# --------------------------------------------------

def test_custom_rule_weight(context_factory):

    config = replace(
        DEFAULT_RISK_CONFIG,
        rule_version="1.1.0",
        first_time_recipient_points=35
    )

    engine = RiskScoringEngine(config)

    result = engine.evaluate(
        context_factory(
            has_previous_completed_transfer=False
        )
    )

    assert result.risk_score == 35

    assert result.risk_level == RiskLevel.MEDIUM

    assert result.rule_version == "1.1.0"


def test_custom_classification_thresholds(
    context_factory
):

    config = replace(
        DEFAULT_RISK_CONFIG,
        rule_version="1.1.0",
        medium_risk_threshold=10,
        high_risk_threshold=20
    )

    engine = RiskScoringEngine(config)

    result = engine.evaluate(
        context_factory(
            source_balance=Decimal("12500.00")
        )
    )

    assert result.risk_score == 20

    assert result.risk_level == RiskLevel.HIGH


def test_custom_amount_threshold(context_factory):

    config = replace(
        DEFAULT_RISK_CONFIG,
        rule_version="1.1.0",
        high_amount_threshold=Decimal("60000.00")
    )

    context = context_factory(
        amount=Decimal("50000.00"),
        historical_average_amount=Decimal("50000.00")
    )

    default_result = RiskScoringEngine().evaluate(
        context
    )

    custom_result = RiskScoringEngine(
        config
    ).evaluate(context)

    assert default_result.risk_score == 25

    assert custom_result.risk_score == 0


def test_policy_version_preserved(context_factory):

    config = replace(
        DEFAULT_RISK_CONFIG,
        rule_version="2.0.0"
    )

    result = RiskScoringEngine(
        config
    ).evaluate(
        context_factory()
    )

    assert result.rule_version == "2.0.0"


# --------------------------------------------------
# Determinism and serialization
# --------------------------------------------------

def test_deterministic_evaluation(
    engine,
    context_factory
):

    context = context_factory(
        amount=Decimal("50000.00"),
        beneficiary_created_at=NOW
    )

    first = engine.evaluate(context)

    second = engine.evaluate(context)

    assert first == second


def test_context_not_modified(
    engine,
    context_factory
):

    context = context_factory()

    original = context.model_dump()

    engine.evaluate(context)

    assert context.model_dump() == original


def test_result_json_serialization(
    engine,
    context_factory
):

    result = engine.evaluate(
        context_factory(
            has_previous_completed_transfer=False
        )
    )

    data = result.model_dump(mode="json")

    assert data["risk_score"] == 10

    assert data["risk_level"] == "LOW"

    assert data["rule_version"] == "1.0.0"

    assert isinstance(data["risk_factors"], list)

    assert data["risk_factors"][0]["rule_id"] == "FR009"


# --------------------------------------------------
# Fail-closed behavior
# --------------------------------------------------

def test_rule_exception_propagated(
    engine,
    context_factory,
    monkeypatch
):

    def failing_rule(context, config):

        raise RuntimeError(
            "Simulated fraud rule failure."
        )

    monkeypatch.setattr(
        risk_engine,
        "RISK_RULES",
        (failing_rule,)
    )

    with pytest.raises(
        RuntimeError,
        match="Simulated fraud rule failure"
    ):

        engine.evaluate(
            context_factory()
        )


def test_invalid_rule_return_rejected(
    engine,
    context_factory,
    monkeypatch
):

    def invalid_rule(context, config):

        return {"points": 25}

    monkeypatch.setattr(
        risk_engine,
        "RISK_RULES",
        (invalid_rule,)
    )

    with pytest.raises(
        TypeError,
        match="invalid risk factor"
    ):

        engine.evaluate(
            context_factory()
        )


def test_duplicate_rule_factors_rejected(
    engine,
    context_factory,
    monkeypatch
):

    def duplicate_rule(context, config):

        return RiskFactor(
            rule_id="FR001",
            name="HIGH_TRANSACTION_AMOUNT",
            points=25,
            reason="High transaction amount."
        )

    monkeypatch.setattr(
        risk_engine,
        "RISK_RULES",
        (duplicate_rule, duplicate_rule)
    )

    with pytest.raises(
        ValidationError,
        match="Duplicate risk rules"
    ):

        engine.evaluate(
            context_factory()
        )