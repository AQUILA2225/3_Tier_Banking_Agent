import pytest
from pydantic import ValidationError

from app.schemas.guardrail import (
    GuardrailCheckResult,
    GuardrailDecision,
    GuardrailEvaluationResult,
    GuardrailPolicyId,
    GuardrailReasonCode,
    GuardrailStage,
)


pytestmark = pytest.mark.unit


def make_check(**overrides):

    data = {
        "policy_id": GuardrailPolicyId.INPUT_VALIDATION,
        "stage": GuardrailStage.INPUT,
        "decision": GuardrailDecision.ALLOW,
        "reason_code": GuardrailReasonCode.VALIDATION_PASSED,
        "policy_version": "1.0.0",
    }

    data.update(overrides)

    return GuardrailCheckResult(**data)


def make_evaluation(**overrides):

    data = {
        "stage": GuardrailStage.INPUT,
        "decision": GuardrailDecision.ALLOW,
        "policy_version": "1.0.0",
        "checks": (make_check(),),
    }

    data.update(overrides)

    return GuardrailEvaluationResult(**data)


def make_confirmation_check():

    return make_check(
        policy_id=GuardrailPolicyId.EXPLICIT_CONFIRMATION,
        stage=GuardrailStage.TRANSACTION,
        decision=GuardrailDecision.REQUIRE_CONFIRMATION,
        reason_code=GuardrailReasonCode.CONFIRMATION_REQUIRED,
    )


def make_review_check():

    return make_check(
        policy_id=GuardrailPolicyId.HUMAN_REVIEW,
        stage=GuardrailStage.TRANSACTION,
        decision=GuardrailDecision.REQUIRE_HUMAN_REVIEW,
        reason_code=GuardrailReasonCode.HUMAN_REVIEW_REQUIRED,
    )


def test_policy_registry():

    assert len(GuardrailPolicyId) == 14

    assert {policy.value for policy in GuardrailPolicyId} == {
        f"GR{number:03d}"
        for number in range(1, 15)
    }


def test_valid_allow_check():

    result = make_check()

    assert result.decision == GuardrailDecision.ALLOW


def test_valid_block_check():

    result = make_check(
        decision=GuardrailDecision.BLOCK,
        reason_code=GuardrailReasonCode.INVALID_INPUT,
    )

    assert result.decision == GuardrailDecision.BLOCK


def test_valid_confirmation_check():

    result = make_confirmation_check()

    assert result.decision == (
        GuardrailDecision.REQUIRE_CONFIRMATION
    )


def test_valid_human_review_check():

    result = make_review_check()

    assert result.decision == (
        GuardrailDecision.REQUIRE_HUMAN_REVIEW
    )


def test_allow_rejects_failure_reason():

    with pytest.raises(ValidationError):
        make_check(
            reason_code=GuardrailReasonCode.INVALID_INPUT,
        )


@pytest.mark.parametrize(
    "reason",
    [
        GuardrailReasonCode.VALIDATION_PASSED,
        GuardrailReasonCode.CONFIRMATION_REQUIRED,
        GuardrailReasonCode.HUMAN_REVIEW_REQUIRED,
    ],
)
def test_block_rejects_invalid_reason(reason):

    with pytest.raises(ValidationError):
        make_check(
            decision=GuardrailDecision.BLOCK,
            reason_code=reason,
        )


@pytest.mark.parametrize(
    "overrides",
    [
        {"policy_id": GuardrailPolicyId.INPUT_VALIDATION},
        {"stage": GuardrailStage.INPUT},
        {"reason_code": GuardrailReasonCode.INVALID_INPUT},
    ],
)
def test_invalid_confirmation_decision(overrides):

    data = make_confirmation_check().model_dump()
    data.update(overrides)

    with pytest.raises(ValidationError):
        GuardrailCheckResult(**data)


@pytest.mark.parametrize(
    "overrides",
    [
        {"policy_id": GuardrailPolicyId.INPUT_VALIDATION},
        {"stage": GuardrailStage.INPUT},
        {"reason_code": GuardrailReasonCode.INVALID_INPUT},
    ],
)
def test_invalid_human_review_decision(overrides):

    data = make_review_check().model_dump()
    data.update(overrides)

    with pytest.raises(ValidationError):
        GuardrailCheckResult(**data)


@pytest.mark.parametrize(
    "value",
    [
        "",
        "1",
        "1.0",
        "v1.0.0",
        "01.0.0",
        "1.0.0 ",
        "1.0.0-beta",
        None,
        100,
        True,
    ],
)
def test_invalid_policy_version(value):

    with pytest.raises(ValidationError):
        make_check(policy_version=value)


@pytest.mark.parametrize(
    "field,value",
    [
        ("policy_id", "GR001"),
        ("stage", "INPUT"),
        ("decision", "ALLOW"),
        ("reason_code", "VALIDATION_PASSED"),
    ],
)
def test_strict_enum_validation(field, value):

    with pytest.raises(ValidationError):
        make_check(**{field: value})


def test_check_rejects_extra_fields():

    with pytest.raises(ValidationError):
        make_check(raw_message="Untrusted customer message")


def test_check_is_immutable():

    result = make_check()

    with pytest.raises(ValidationError):
        result.decision = GuardrailDecision.BLOCK


def test_check_json_serialization():

    result = make_check().model_dump(mode="json")

    assert result == {
        "policy_id": "GR001",
        "stage": "INPUT",
        "decision": "ALLOW",
        "reason_code": "VALIDATION_PASSED",
        "policy_version": "1.0.0",
    }


def test_valid_evaluation():

    result = make_evaluation()

    assert result.is_allowed is True
    assert len(result.checks) == 1


def test_empty_evaluation_rejected():

    with pytest.raises(ValidationError):
        make_evaluation(checks=())


def test_duplicate_policy_rejected():

    with pytest.raises(ValidationError):
        make_evaluation(
            checks=(make_check(), make_check()),
        )


def test_stage_mismatch_rejected():

    with pytest.raises(ValidationError):
        make_evaluation(
            stage=GuardrailStage.OUTPUT,
        )


def test_policy_version_mismatch_rejected():

    with pytest.raises(ValidationError):
        make_evaluation(policy_version="2.0.0")


def test_block_has_priority_over_allow():

    blocked = make_check(
        policy_id=GuardrailPolicyId.PROMPT_INJECTION,
        decision=GuardrailDecision.BLOCK,
        reason_code=(
            GuardrailReasonCode.PROMPT_INJECTION_DETECTED
        ),
    )

    result = make_evaluation(
        decision=GuardrailDecision.BLOCK,
        checks=(make_check(), blocked),
    )

    assert result.is_allowed is False


def test_block_has_priority_over_all_decisions():

    blocked = make_check(
        policy_id=GuardrailPolicyId.FRAUD_PROTECTION,
        stage=GuardrailStage.TRANSACTION,
        decision=GuardrailDecision.BLOCK,
        reason_code=GuardrailReasonCode.FRAUD_VALIDATION_FAILED,
    )

    result = make_evaluation(
        stage=GuardrailStage.TRANSACTION,
        decision=GuardrailDecision.BLOCK,
        checks=(
            make_confirmation_check(),
            make_review_check(),
            blocked,
        ),
    )

    assert result.is_allowed is False


def test_confirmation_has_priority_over_human_review():

    result = make_evaluation(
        stage=GuardrailStage.TRANSACTION,
        decision=GuardrailDecision.REQUIRE_CONFIRMATION,
        checks=(
            make_confirmation_check(),
            make_review_check(),
        ),
    )

    assert result.is_allowed is False


def test_human_review_has_priority_over_allow():

    allowed = make_check(
        policy_id=GuardrailPolicyId.TRANSACTION_VALIDATION,
        stage=GuardrailStage.TRANSACTION,
    )

    result = make_evaluation(
        stage=GuardrailStage.TRANSACTION,
        decision=GuardrailDecision.REQUIRE_HUMAN_REVIEW,
        checks=(allowed, make_review_check()),
    )

    assert result.is_allowed is False


def test_inconsistent_evaluation_decision_rejected():

    with pytest.raises(ValidationError):
        make_evaluation(
            decision=GuardrailDecision.BLOCK,
        )


def test_evaluation_rejects_extra_fields():

    with pytest.raises(ValidationError):
        make_evaluation(raw_message="Sensitive data")


def test_evaluation_is_immutable():

    result = make_evaluation()

    with pytest.raises(ValidationError):
        result.decision = GuardrailDecision.BLOCK


def test_evaluation_rejects_mutable_check_list():

    with pytest.raises(ValidationError):
        make_evaluation(checks=[make_check()])


def test_evaluation_rejects_excessive_checks():

    with pytest.raises(ValidationError):
        make_evaluation(
            checks=(make_check(),) * 15,
        )


def test_multiple_successful_checks():

    second = make_check(
        policy_id=GuardrailPolicyId.BANKING_SCOPE,
    )

    result = make_evaluation(
        checks=(make_check(), second),
    )

    assert result.is_allowed is True
    assert len(result.checks) == 2