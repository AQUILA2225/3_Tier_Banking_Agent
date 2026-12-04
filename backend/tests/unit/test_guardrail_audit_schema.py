from uuid import UUID, uuid4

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

from app.schemas.guardrail_audit import (
    GuardrailAuditEvent,
    GuardrailAuditRecord,
    resolve_audit_event,
)


pytestmark = pytest.mark.unit


def build_evaluation(
    *,
    stage=GuardrailStage.INPUT,
    policy_id=GuardrailPolicyId.INPUT_VALIDATION,
    decision=GuardrailDecision.ALLOW,
    reason=GuardrailReasonCode.VALIDATION_PASSED,
):

    check = GuardrailCheckResult(
        policy_id=policy_id,
        stage=stage,
        decision=decision,
        reason_code=reason,
        policy_version="1.0.0",
    )

    return GuardrailEvaluationResult(
        stage=stage,
        decision=decision,
        policy_version="1.0.0",
        checks=(check,),
    )


@pytest.fixture
def evaluation():

    return build_evaluation()


@pytest.mark.parametrize(
    "stage,policy_id,decision,reason,expected",
    [
        (
            GuardrailStage.INPUT,
            GuardrailPolicyId.INPUT_VALIDATION,
            GuardrailDecision.ALLOW,
            GuardrailReasonCode.VALIDATION_PASSED,
            GuardrailAuditEvent.EVALUATION_ALLOWED,
        ),
        (
            GuardrailStage.INPUT,
            GuardrailPolicyId.INPUT_VALIDATION,
            GuardrailDecision.BLOCK,
            GuardrailReasonCode.INVALID_INPUT,
            GuardrailAuditEvent.INPUT_BLOCKED,
        ),
        (
            GuardrailStage.INPUT,
            GuardrailPolicyId.PROMPT_INJECTION,
            GuardrailDecision.BLOCK,
            GuardrailReasonCode.PROMPT_INJECTION_DETECTED,
            GuardrailAuditEvent.PROMPT_INJECTION_BLOCKED,
        ),
        (
            GuardrailStage.OUTPUT,
            GuardrailPolicyId.SENSITIVE_INFORMATION,
            GuardrailDecision.BLOCK,
            GuardrailReasonCode.SENSITIVE_INFORMATION_DETECTED,
            GuardrailAuditEvent.PRIVACY_BLOCKED,
        ),
        (
            GuardrailStage.INPUT,
            GuardrailPolicyId.BANKING_SCOPE,
            GuardrailDecision.BLOCK,
            GuardrailReasonCode.UNSUPPORTED_BANKING_REQUEST,
            GuardrailAuditEvent.SCOPE_BLOCKED,
        ),
        (
            GuardrailStage.OUTPUT,
            GuardrailPolicyId.OUTPUT_VALIDATION,
            GuardrailDecision.BLOCK,
            GuardrailReasonCode.INVALID_OUTPUT,
            GuardrailAuditEvent.OUTPUT_BLOCKED,
        ),
        (
            GuardrailStage.TOOL,
            GuardrailPolicyId.TOOL_ALLOWLIST,
            GuardrailDecision.BLOCK,
            GuardrailReasonCode.TOOL_NOT_ALLOWED,
            GuardrailAuditEvent.TOOL_BLOCKED,
        ),
        (
            GuardrailStage.TRANSACTION,
            GuardrailPolicyId.EXPLICIT_CONFIRMATION,
            GuardrailDecision.REQUIRE_CONFIRMATION,
            GuardrailReasonCode.CONFIRMATION_REQUIRED,
            GuardrailAuditEvent.CONFIRMATION_REQUIRED,
        ),
        (
            GuardrailStage.TRANSACTION,
            GuardrailPolicyId.ACCOUNT_OWNERSHIP,
            GuardrailDecision.BLOCK,
            GuardrailReasonCode.UNAUTHORIZED_ACCESS,
            GuardrailAuditEvent.TRANSACTION_BLOCKED,
        ),
        (
            GuardrailStage.TRANSACTION,
            GuardrailPolicyId.HUMAN_REVIEW,
            GuardrailDecision.REQUIRE_HUMAN_REVIEW,
            GuardrailReasonCode.HUMAN_REVIEW_REQUIRED,
            GuardrailAuditEvent.HUMAN_REVIEW_REQUIRED,
        ),
        (
            GuardrailStage.SYSTEM,
            GuardrailPolicyId.FAIL_CLOSED,
            GuardrailDecision.BLOCK,
            GuardrailReasonCode.GUARDRAIL_UNAVAILABLE,
            GuardrailAuditEvent.EVALUATION_FAILED,
        ),
        (
            GuardrailStage.SYSTEM,
            GuardrailPolicyId.AUDITABILITY,
            GuardrailDecision.BLOCK,
            GuardrailReasonCode.AUDIT_FAILURE,
            GuardrailAuditEvent.EVALUATION_FAILED,
        ),
        (
            GuardrailStage.SYSTEM,
            GuardrailPolicyId.FAIL_CLOSED,
            GuardrailDecision.BLOCK,
            GuardrailReasonCode.INVALID_INPUT,
            GuardrailAuditEvent.EVALUATION_FAILED,
        ),
    ],
)
def test_event_resolution(
    stage,
    policy_id,
    decision,
    reason,
    expected,
):

    evaluation = build_evaluation(
        stage=stage,
        policy_id=policy_id,
        decision=decision,
        reason=reason,
    )

    assert resolve_audit_event(evaluation) == expected


def test_create_record(evaluation):

    user_id = uuid4()
    request_id = uuid4()

    record = GuardrailAuditRecord.from_evaluation(
        evaluation,
        user_id=user_id,
        request_id=request_id,
    )

    assert record.event == (
        GuardrailAuditEvent.EVALUATION_ALLOWED
    )

    assert record.user_id == user_id
    assert record.request_id == request_id
    assert record.transaction_id is None
    assert record.event_id.int != 0


def test_unique_event_ids(evaluation):

    first = GuardrailAuditRecord.from_evaluation(
        evaluation
    )

    second = GuardrailAuditRecord.from_evaluation(
        evaluation
    )

    assert first.event_id != second.event_id


def test_mismatched_event_rejected(evaluation):

    with pytest.raises(ValidationError):

        GuardrailAuditRecord(
            event=GuardrailAuditEvent.INPUT_BLOCKED,
            evaluation=evaluation,
        )


@pytest.mark.parametrize(
    "field",
    [
        "event_id",
        "user_id",
        "transaction_id",
        "request_id",
    ],
)
def test_nil_uuid_rejected(evaluation, field):

    data = {
        "event": GuardrailAuditEvent.EVALUATION_ALLOWED,
        "evaluation": evaluation,
        field: UUID(int=0),
    }

    with pytest.raises(ValidationError):

        GuardrailAuditRecord(**data)


@pytest.mark.parametrize(
    "field",
    [
        "event_id",
        "user_id",
        "transaction_id",
        "request_id",
    ],
)
def test_string_uuid_rejected(evaluation, field):

    data = {
        "event": GuardrailAuditEvent.EVALUATION_ALLOWED,
        "evaluation": evaluation,
        field: str(uuid4()),
    }

    with pytest.raises(ValidationError):

        GuardrailAuditRecord(**data)


@pytest.mark.parametrize(
    "field",
    [
        "prompt",
        "password",
        "token",
        "raw_output",
        "tool_arguments",
        "exception_message",
        "event_details",
    ],
)
def test_unknown_metadata_rejected(
    evaluation,
    field,
):

    data = {
        "event": GuardrailAuditEvent.EVALUATION_ALLOWED,
        "evaluation": evaluation,
        field: "sensitive-test-value",
    }

    with pytest.raises(ValidationError) as exc:

        GuardrailAuditRecord(**data)

    assert "sensitive-test-value" not in str(exc.value)


def test_transaction_requires_user():

    evaluation = build_evaluation(
        stage=GuardrailStage.TRANSACTION,
        policy_id=GuardrailPolicyId.ACCOUNT_OWNERSHIP,
    )

    with pytest.raises(ValidationError):

        GuardrailAuditRecord.from_evaluation(
            evaluation,
            transaction_id=uuid4(),
        )


def test_transaction_requires_transaction_stage(
    evaluation,
):

    with pytest.raises(ValidationError):

        GuardrailAuditRecord.from_evaluation(
            evaluation,
            user_id=uuid4(),
            transaction_id=uuid4(),
        )


def test_valid_transaction_record():

    evaluation = build_evaluation(
        stage=GuardrailStage.TRANSACTION,
        policy_id=GuardrailPolicyId.ACCOUNT_OWNERSHIP,
    )

    transaction_id = uuid4()

    record = GuardrailAuditRecord.from_evaluation(
        evaluation,
        user_id=uuid4(),
        transaction_id=transaction_id,
    )

    assert record.transaction_id == transaction_id


def test_record_is_immutable(evaluation):

    record = GuardrailAuditRecord.from_evaluation(
        evaluation
    )

    with pytest.raises(ValidationError):

        record.user_id = uuid4()


def test_safe_event_details(evaluation):

    record = GuardrailAuditRecord.from_evaluation(
        evaluation,
        user_id=uuid4(),
        request_id=uuid4(),
    )

    assert record.build_event_details() == {
        "category": "GUARDRAIL_SECURITY",
        "stage": "INPUT",
        "policy_version": "1.0.0",
        "decision": "ALLOW",
        "checks": [
            {
                "policy_id": "GR001",
                "decision": "ALLOW",
                "reason_code": "VALIDATION_PASSED",
            }
        ],
    }


def test_event_details_are_independent(evaluation):

    record = GuardrailAuditRecord.from_evaluation(
        evaluation
    )

    details = record.build_event_details()

    details["decision"] = "BLOCK"
    details["checks"].clear()

    fresh_details = record.build_event_details()

    assert fresh_details["decision"] == "ALLOW"
    assert len(fresh_details["checks"]) == 1


def test_record_round_trip(evaluation):

    record = GuardrailAuditRecord.from_evaluation(
        evaluation
    )

    restored = GuardrailAuditRecord.model_validate(
        record.model_dump(mode="python")
    )

    assert restored == record