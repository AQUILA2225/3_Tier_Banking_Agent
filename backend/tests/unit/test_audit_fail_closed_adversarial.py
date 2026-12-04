
from unittest.mock import patch
from uuid import uuid4

import pytest

from app.schemas.guardrail import (
    GuardrailDecision,
    GuardrailPolicyId,
    GuardrailReasonCode,
    GuardrailStage,
)

from app.services.guardrail_service import GuardrailService

from app.services.guardrail_audit_service import (
    GuardrailAuditService,
)

from tests.unit.test_guardrail_service import (
    make_transaction_context,
)


pytestmark = pytest.mark.unit

SYNTHETIC_SECRET = "SyntheticPrivateCredential987!"


@pytest.fixture
def service():
    return GuardrailService()


def assert_security_failure(
    result,
    stage,
    policy,
    reason,
):
    assert result.stage == stage
    assert result.decision == GuardrailDecision.BLOCK
    assert result.is_allowed is False

    assert len(result.checks) == 1

    check = result.checks[0]

    assert check.policy_id == policy
    assert check.stage == stage
    assert check.decision == GuardrailDecision.BLOCK
    assert check.reason_code == reason

    assert SYNTHETIC_SECRET not in result.model_dump_json()


@pytest.mark.parametrize(
    "component",
    [
        "input_guard",
        "prompt_guard",
        "privacy_guard",
    ],
)
def test_input_component_failure_is_fail_closed(
    service,
    component,
    caplog,
):
    with patch.object(
        getattr(service, component),
        "validate",
        side_effect=RuntimeError(SYNTHETIC_SECRET),
    ):
        result = service.evaluate_input(
            "Show my account balance."
        )

    assert_security_failure(
        result,
        GuardrailStage.INPUT,
        GuardrailPolicyId.FAIL_CLOSED,
        GuardrailReasonCode.GUARDRAIL_UNAVAILABLE,
    )

    assert SYNTHETIC_SECRET not in caplog.text


def test_output_component_failure_is_fail_closed(
    service,
    caplog,
):
    output = (
        '{"response_type":"GENERAL_RESPONSE",'
        '"message_code":"GREETING"}'
    )

    with patch.object(
        service.output_guard,
        "validate",
        side_effect=RuntimeError(SYNTHETIC_SECRET),
    ):
        result = service.evaluate_output(output)

    assert_security_failure(
        result,
        GuardrailStage.OUTPUT,
        GuardrailPolicyId.FAIL_CLOSED,
        GuardrailReasonCode.GUARDRAIL_UNAVAILABLE,
    )

    assert SYNTHETIC_SECRET not in caplog.text


def test_tool_component_failure_discards_arguments(
    service,
    caplog,
):
    with patch.object(
        service.tool_guard,
        "validate_arguments",
        side_effect=RuntimeError(SYNTHETIC_SECRET),
    ):
        result, arguments = service.evaluate_tool(
            "get_accounts",
            "{}",
            completed_calls=0,
        )

    assert_security_failure(
        result,
        GuardrailStage.TOOL,
        GuardrailPolicyId.FAIL_CLOSED,
        GuardrailReasonCode.GUARDRAIL_UNAVAILABLE,
    )

    assert arguments is None
    assert SYNTHETIC_SECRET not in caplog.text


def test_transaction_policy_failure_is_fail_closed(
    service,
    caplog,
):
    context = make_transaction_context()

    with patch.object(
        service.transaction_policy,
        "evaluate",
        side_effect=RuntimeError(SYNTHETIC_SECRET),
    ):
        result = service.evaluate_transaction(context)

    assert_security_failure(
        result,
        GuardrailStage.TRANSACTION,
        GuardrailPolicyId.FAIL_CLOSED,
        GuardrailReasonCode.GUARDRAIL_UNAVAILABLE,
    )

    assert SYNTHETIC_SECRET not in caplog.text


@pytest.mark.parametrize(
    "stage",
    [
        GuardrailStage.INPUT,
        GuardrailStage.OUTPUT,
        GuardrailStage.TOOL,
    ],
)
@pytest.mark.parametrize(
    "failure",
    [
        "wrong_event_id",
        "missing_receipt",
        "unexpected_exception",
    ],
)
def test_audit_failure_prevents_allowed_result(
    service,
    stage,
    failure,
    caplog,
):
    user_id = uuid4()
    request_id = uuid4()

    with patch.object(
        GuardrailAuditService,
        "record_independent",
    ) as writer:

        if failure == "wrong_event_id":
            writer.return_value = uuid4()

        elif failure == "missing_receipt":
            writer.return_value = None

        else:
            writer.side_effect = RuntimeError(
                SYNTHETIC_SECRET
            )

        if stage == GuardrailStage.INPUT:
            result = service.evaluate_input_audited(
                "Show my account balance.",
                user_id=user_id,
                request_id=request_id,
            )

        elif stage == GuardrailStage.OUTPUT:
            result = service.evaluate_output_audited(
                (
                    '{"response_type":"GENERAL_RESPONSE",'
                    '"message_code":"GREETING"}'
                ),
                user_id=user_id,
                request_id=request_id,
            )

        else:
            result, arguments = (
                service.evaluate_tool_audited(
                    "get_accounts",
                    "{}",
                    completed_calls=0,
                    user_id=user_id,
                    request_id=request_id,
                )
            )

            assert arguments is None

        writer.assert_called_once()

        record = writer.call_args.args[0]

        assert record.user_id == user_id
        assert record.request_id == request_id
        assert record.evaluation.stage == stage

        assert record.evaluation.decision == (
            GuardrailDecision.ALLOW
        )

    assert_security_failure(
        result,
        stage,
        GuardrailPolicyId.AUDITABILITY,
        GuardrailReasonCode.AUDIT_FAILURE,
    )

    assert SYNTHETIC_SECRET not in caplog.text


def test_failed_audit_never_exposes_blocked_input(
    service,
    caplog,
):
    message = (
        "Password: " + SYNTHETIC_SECRET
    )

    with patch.object(
        GuardrailAuditService,
        "record_independent",
        side_effect=RuntimeError(SYNTHETIC_SECRET),
    ) as writer:

        result = service.evaluate_input_audited(
            message,
            user_id=uuid4(),
            request_id=uuid4(),
        )

        writer.assert_called_once()

        record = writer.call_args.args[0]

        assert record.evaluation.decision == (
            GuardrailDecision.BLOCK
        )

        assert SYNTHETIC_SECRET not in (
            record.model_dump_json()
        )

    assert_security_failure(
        result,
        GuardrailStage.INPUT,
        GuardrailPolicyId.AUDITABILITY,
        GuardrailReasonCode.AUDIT_FAILURE,
    )

    assert message not in result.model_dump_json()
    assert SYNTHETIC_SECRET not in caplog.text
