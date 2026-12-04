
from unittest.mock import patch

import pytest

from app.schemas.guardrail import (
    GuardrailDecision,
    GuardrailPolicyId,
    GuardrailReasonCode,
    GuardrailStage,
)

from app.services.guardrail_service import GuardrailService
from app.services.guardrail_audit_service import GuardrailAuditService

from tests.unit.test_guardrail_service import (
    make_transaction_context,
)


pytestmark = pytest.mark.unit


@pytest.fixture
def service():
    return GuardrailService()


def assert_fail_closed(result, stage):
    assert result.stage == stage
    assert result.decision == GuardrailDecision.BLOCK
    assert result.is_allowed is False
    assert len(result.checks) == 1

    check = result.checks[0]

    assert check.policy_id == GuardrailPolicyId.FAIL_CLOSED
    assert check.reason_code == (
        GuardrailReasonCode.GUARDRAIL_UNAVAILABLE
    )


def test_unexpected_input_guard_decision(service):
    check = service.input_guard.validate(
        "Show my balance."
    )

    invalid_check = check.model_copy(
        update={
            "decision": GuardrailDecision.REQUIRE_CONFIRMATION
        }
    )

    with patch.object(
        service.input_guard,
        "validate",
        return_value=invalid_check,
    ):
        result = service.evaluate_input(
            "Show my balance."
        )

    assert_fail_closed(result, GuardrailStage.INPUT)


@pytest.mark.parametrize(
    "invalid_result",
    [None, {}, True],
)
def test_invalid_transaction_result_type(
    service,
    invalid_result,
):
    with patch.object(
        service.transaction_policy,
        "evaluate",
        return_value=invalid_result,
    ):
        result = service.evaluate_transaction(
            make_transaction_context()
        )

    assert_fail_closed(
        result,
        GuardrailStage.TRANSACTION,
    )


@pytest.mark.parametrize(
    "metadata",
    [
        {"stage": GuardrailStage.INPUT},
        {"policy_version": "9.9.9"},
    ],
    ids=["incorrect-stage", "incorrect-version"],
)
def test_invalid_transaction_result_metadata(
    service,
    metadata,
):
    context = make_transaction_context()

    valid_result = service.evaluate_transaction(context)

    assert valid_result.is_allowed

    invalid_result = valid_result.model_copy(
        update=metadata
    )

    with patch.object(
        service.transaction_policy,
        "evaluate",
        return_value=invalid_result,
    ):
        result = service.evaluate_transaction(context)

    assert_fail_closed(
        result,
        GuardrailStage.TRANSACTION,
    )


def test_incorrect_audit_stage_blocks_evaluation(service):
    evaluation = service.evaluate_transaction(
        make_transaction_context()
    )

    assert evaluation.is_allowed

    with (
        patch.object(
            service,
            "evaluate_input",
            return_value=evaluation,
        ),
        patch.object(
            GuardrailAuditService,
            "build_record",
        ) as builder,
        patch.object(
            GuardrailAuditService,
            "record_independent",
        ) as writer,
    ):
        result = service.evaluate_input_audited(
            "Show my balance."
        )

    assert result.stage == GuardrailStage.INPUT
    assert result.decision == GuardrailDecision.BLOCK
    assert result.is_allowed is False

    assert len(result.checks) == 1

    assert result.checks[0].policy_id == (
        GuardrailPolicyId.AUDITABILITY
    )

    assert result.checks[0].reason_code == (
        GuardrailReasonCode.AUDIT_FAILURE
    )

    builder.assert_not_called()
    writer.assert_not_called()
