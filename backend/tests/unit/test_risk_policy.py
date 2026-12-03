from dataclasses import FrozenInstanceError, replace

import pytest

from app.fraud.risk_config import DEFAULT_RISK_CONFIG

from app.fraud.risk_policy import (
    RiskPolicy,
    RiskDecision,
    RiskPolicyDecision,
    InvalidRiskAssessmentError
)

from app.models import (
    RiskLevel,
    TransactionStatus
)

from app.schemas.fraud import (
    RiskRuleId,
    RiskFactor,
    RiskAssessmentResult
)


pytestmark = pytest.mark.unit


# --------------------------------------------------
# Fixtures
# --------------------------------------------------

@pytest.fixture
def policy():

    return RiskPolicy()


@pytest.fixture
def assessment_factory():

    def factory(
        rule_ids=(),
        config=DEFAULT_RISK_CONFIG
    ):

        policy = RiskPolicy(config)

        weights = policy._get_rule_weights()

        factors = tuple(
            RiskFactor(
                rule_id=rule_id,
                name=rule_id.name,
                points=weights[rule_id],
                reason="Fraud policy test factor."
            )
            for rule_id in rule_ids
        )

        score = min(
            config.max_risk_score,
            sum(
                factor.points
                for factor in factors
            )
        )

        return RiskAssessmentResult(
            risk_score=score,
            risk_level=policy.classify(score),
            risk_factors=factors,
            rule_version=config.rule_version
        )

    return factory


# --------------------------------------------------
# Policy initialization
# --------------------------------------------------

def test_default_policy_configuration(policy):

    assert policy.config == DEFAULT_RISK_CONFIG


@pytest.mark.parametrize(
    "config",
    [None, {}, "invalid", 100]
)
def test_invalid_policy_configuration(config):

    with pytest.raises(TypeError):

        RiskPolicy(config)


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
def test_classification_boundaries(
    policy,
    score,
    expected
):

    assert policy.classify(score) == expected


@pytest.mark.parametrize(
    "score",
    [-1, 101, True, False, 30.0, "30", None, []]
)
def test_invalid_risk_score(policy, score):

    with pytest.raises(
        InvalidRiskAssessmentError,
        match="Invalid risk score"
    ):

        policy.classify(score)


@pytest.mark.parametrize(
    "score, expected",
    [
        (19, RiskLevel.LOW),
        (20, RiskLevel.MEDIUM),
        (49, RiskLevel.MEDIUM),
        (50, RiskLevel.HIGH)
    ]
)
def test_custom_classification_thresholds(
    score,
    expected
):

    config = replace(
        DEFAULT_RISK_CONFIG,
        rule_version="1.1.0",
        medium_risk_threshold=20,
        high_risk_threshold=50
    )

    policy = RiskPolicy(config)

    assert policy.classify(score) == expected


# --------------------------------------------------
# Decision policy
# --------------------------------------------------

@pytest.mark.parametrize(
    "rule_ids, score, level, requires_review",
    [
        (
            (),
            0,
            RiskLevel.LOW,
            False
        ),
        (
            (RiskRuleId.HIGH_TRANSACTION_AMOUNT,),
            25,
            RiskLevel.LOW,
            False
        ),
        (
            (
                RiskRuleId.HIGH_BALANCE_UTILIZATION,
                RiskRuleId.FIRST_TIME_RECIPIENT
            ),
            30,
            RiskLevel.MEDIUM,
            True
        ),
        (
            (RiskRuleId.VERY_HIGH_TRANSACTION_AMOUNT,),
            40,
            RiskLevel.MEDIUM,
            True
        ),
        (
            (
                RiskRuleId.VERY_HIGH_TRANSACTION_AMOUNT,
                RiskRuleId.HIGH_BALANCE_UTILIZATION,
                RiskRuleId.FIRST_TIME_RECIPIENT
            ),
            70,
            RiskLevel.HIGH,
            True
        ),
        (
            (
                RiskRuleId.VERY_HIGH_TRANSACTION_AMOUNT,
                RiskRuleId.HIGH_BALANCE_UTILIZATION,
                RiskRuleId.HIGH_TRANSACTION_VELOCITY,
                RiskRuleId.HIGH_DAILY_FREQUENCY
            ),
            100,
            RiskLevel.HIGH,
            True
        )
    ]
)
def test_risk_policy_decisions(
    policy,
    assessment_factory,
    rule_ids,
    score,
    level,
    requires_review
):

    assessment = assessment_factory(rule_ids)

    result = policy.decide(assessment)

    assert isinstance(
        result,
        RiskPolicyDecision
    )

    assert result.risk_score == score

    assert result.risk_level == level

    assert result.requires_human_review is requires_review

    assert result.rule_version == "1.0.0"

    if requires_review:

        assert result.decision == (
            RiskDecision.REQUIRE_HUMAN_REVIEW
        )

        assert result.target_status == (
            TransactionStatus.PENDING_REVIEW
        )

    else:

        assert result.decision == (
            RiskDecision.CONTINUE_VALIDATION
        )

        assert result.target_status == (
            TransactionStatus.PENDING
        )

    assert result.target_status not in (
        TransactionStatus.APPROVED,
        TransactionStatus.COMPLETED
    )


# --------------------------------------------------
# Rule weight validation
# --------------------------------------------------

@pytest.mark.parametrize(
    "rule_id, expected_points",
    [
        (RiskRuleId.HIGH_TRANSACTION_AMOUNT, 25),
        (RiskRuleId.VERY_HIGH_TRANSACTION_AMOUNT, 40),
        (RiskRuleId.HIGH_BALANCE_UTILIZATION, 20),
        (RiskRuleId.NEW_BENEFICIARY, 15),
        (RiskRuleId.HIGH_TRANSACTION_VELOCITY, 25),
        (RiskRuleId.HIGH_DAILY_FREQUENCY, 20),
        (RiskRuleId.UNUSUAL_TRANSACTION_AMOUNT, 20),
        (RiskRuleId.REPEATED_FAILED_TRANSFERS, 20),
        (RiskRuleId.FIRST_TIME_RECIPIENT, 10)
    ]
)
def test_configured_rule_weights(
    policy,
    rule_id,
    expected_points
):

    assert policy._get_rule_weights()[
        rule_id
    ] == expected_points


@pytest.mark.parametrize(
    "rule_id",
    list(RiskRuleId)
)
def test_incorrect_rule_weight_rejected(
    policy,
    assessment_factory,
    rule_id
):

    assessment = assessment_factory(
        (rule_id,)
    )

    factor = assessment.risk_factors[0]

    incorrect_points = factor.points + 1

    modified_factor = factor.model_copy(
        update={
            "points": incorrect_points
        }
    )

    modified_assessment = assessment.model_copy(
        update={
            "risk_factors": (modified_factor,),
            "risk_score": incorrect_points,
            "risk_level": policy.classify(
                incorrect_points
            )
        }
    )

    with pytest.raises(
        InvalidRiskAssessmentError,
        match="weight does not match"
    ):

        policy.decide(modified_assessment)


# --------------------------------------------------
# Assessment consistency validation
# --------------------------------------------------

def test_invalid_rule_version(
    policy,
    assessment_factory
):

    assessment = assessment_factory()

    modified = assessment.model_copy(
        update={
            "rule_version": "2.0.0"
        }
    )

    with pytest.raises(
        InvalidRiskAssessmentError,
        match="version does not match"
    ):

        policy.decide(modified)


def test_invalid_rule_name(
    policy,
    assessment_factory
):

    assessment = assessment_factory(
        (RiskRuleId.HIGH_TRANSACTION_AMOUNT,)
    )

    factor = assessment.risk_factors[0].model_copy(
        update={
            "name": "INCORRECT_RULE_NAME"
        }
    )

    modified = assessment.model_copy(
        update={
            "risk_factors": (factor,)
        }
    )

    with pytest.raises(
        InvalidRiskAssessmentError,
        match="name does not match"
    ):

        policy.decide(modified)


def test_incorrect_risk_classification(
    policy,
    assessment_factory
):

    assessment = assessment_factory(
        (RiskRuleId.VERY_HIGH_TRANSACTION_AMOUNT,)
    )

    modified = assessment.model_copy(
        update={
            "risk_level": RiskLevel.LOW
        }
    )

    with pytest.raises(
        InvalidRiskAssessmentError,
        match="classification does not match"
    ):

        policy.decide(modified)


def test_incorrect_risk_score(
    policy,
    assessment_factory
):

    assessment = assessment_factory(
        (RiskRuleId.HIGH_TRANSACTION_AMOUNT,)
    )

    modified = assessment.model_copy(
        update={
            "risk_score": 0
        }
    )

    with pytest.raises(
        InvalidRiskAssessmentError,
        match="score does not match"
    ):

        policy.decide(modified)


def test_duplicate_rule_rejected(
    policy,
    assessment_factory
):

    assessment = assessment_factory(
        (RiskRuleId.HIGH_TRANSACTION_AMOUNT,)
    )

    factor = assessment.risk_factors[0]

    modified = assessment.model_copy(
        update={
            "risk_factors": (factor, factor),
            "risk_score": 50,
            "risk_level": RiskLevel.MEDIUM
        }
    )

    with pytest.raises(
        InvalidRiskAssessmentError,
        match="Duplicate risk rule"
    ):

        policy.decide(modified)


def test_conflicting_amount_rules_rejected(
    policy,
    assessment_factory
):

    first = assessment_factory(
        (RiskRuleId.HIGH_TRANSACTION_AMOUNT,)
    )

    second = assessment_factory(
        (RiskRuleId.VERY_HIGH_TRANSACTION_AMOUNT,)
    )

    modified = first.model_copy(
        update={
            "risk_factors": (
                first.risk_factors[0],
                second.risk_factors[0]
            ),
            "risk_score": 65,
            "risk_level": RiskLevel.MEDIUM
        }
    )

    with pytest.raises(
        InvalidRiskAssessmentError,
        match="Conflicting amount risk rules"
    ):

        policy.decide(modified)


@pytest.mark.parametrize(
    "assessment",
    [None, {}, "invalid", 100]
)
def test_invalid_assessment_type(
    policy,
    assessment
):

    with pytest.raises(TypeError):

        policy.decide(assessment)


# --------------------------------------------------
# Custom policy configuration
# --------------------------------------------------

def test_custom_rule_weight(
    assessment_factory
):

    config = replace(
        DEFAULT_RISK_CONFIG,
        rule_version="1.1.0",
        first_time_recipient_points=35
    )

    policy = RiskPolicy(config)

    assessment = assessment_factory(
        (RiskRuleId.FIRST_TIME_RECIPIENT,),
        config=config
    )

    result = policy.decide(assessment)

    assert result.risk_score == 35

    assert result.risk_level == RiskLevel.MEDIUM

    assert result.requires_human_review is True

    assert result.rule_version == "1.1.0"


def test_custom_policy_requires_review(
    assessment_factory
):

    config = replace(
        DEFAULT_RISK_CONFIG,
        rule_version="1.1.0",
        medium_risk_threshold=10,
        high_risk_threshold=20
    )

    policy = RiskPolicy(config)

    assessment = assessment_factory(
        (RiskRuleId.FIRST_TIME_RECIPIENT,),
        config=config
    )

    result = policy.decide(assessment)

    assert result.risk_score == 10

    assert result.risk_level == RiskLevel.MEDIUM

    assert result.requires_human_review is True


# --------------------------------------------------
# Immutability and deterministic behavior
# --------------------------------------------------

def test_policy_decision_immutable(
    policy,
    assessment_factory
):

    result = policy.decide(
        assessment_factory()
    )

    with pytest.raises(FrozenInstanceError):

        result.requires_human_review = True


def test_deterministic_policy_decision(
    policy,
    assessment_factory
):

    assessment = assessment_factory(
        (RiskRuleId.VERY_HIGH_TRANSACTION_AMOUNT,)
    )

    first = policy.decide(assessment)

    second = policy.decide(assessment)

    assert first == second


def test_assessment_not_modified(
    policy,
    assessment_factory
):

    assessment = assessment_factory(
        (RiskRuleId.VERY_HIGH_TRANSACTION_AMOUNT,)
    )

    original = assessment.model_dump()

    policy.decide(assessment)

    assert assessment.model_dump() == original