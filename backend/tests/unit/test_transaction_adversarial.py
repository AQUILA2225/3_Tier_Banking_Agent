
from datetime import timedelta
from decimal import Decimal
from uuid import uuid4

import pytest

from app.schemas.guardrail import (
    GuardrailDecision,
    GuardrailPolicyId,
    GuardrailReasonCode,
    GuardrailStage,
)
from app.services.guardrail_service import GuardrailService

from tests.unit.test_guardrail_service import (
    make_transaction_context,
)


pytestmark = pytest.mark.unit


@pytest.fixture
def service():
    return GuardrailService()


def evaluate(service, context):
    result = service.evaluate_transaction(context)

    assert result.stage == GuardrailStage.TRANSACTION

    checks = {
        check.policy_id: check
        for check in result.checks
    }

    assert set(checks) == {
        GuardrailPolicyId.ACCOUNT_OWNERSHIP,
        GuardrailPolicyId.EXPLICIT_CONFIRMATION,
        GuardrailPolicyId.TRANSACTION_VALIDATION,
        GuardrailPolicyId.FRAUD_PROTECTION,
        GuardrailPolicyId.HUMAN_REVIEW,
    }

    assert all(
        check.policy_version == service.config.policy_version
        for check in result.checks
    )

    return result, checks


@pytest.mark.parametrize(
    "field,policy,reason",
    [
        (
            "ownership_verified",
            GuardrailPolicyId.ACCOUNT_OWNERSHIP,
            GuardrailReasonCode.UNAUTHORIZED_ACCESS,
        ),
        (
            "transaction_validated",
            GuardrailPolicyId.TRANSACTION_VALIDATION,
            GuardrailReasonCode.TRANSACTION_VALIDATION_FAILED,
        ),
        (
            "fraud_validated",
            GuardrailPolicyId.FRAUD_PROTECTION,
            GuardrailReasonCode.FRAUD_VALIDATION_FAILED,
        ),
    ],
)
def test_security_block_overrides_confirmation_and_review(
    service,
    field,
    policy,
    reason,
):
    context = make_transaction_context(
        confirmation=None,
        requires_human_review=True,
        human_review_approved=False,
        **{field: False},
    )

    result, checks = evaluate(service, context)

    assert result.decision == GuardrailDecision.BLOCK
    assert result.is_allowed is False

    assert checks[policy].decision == GuardrailDecision.BLOCK
    assert checks[policy].reason_code == reason

    assert checks[
        GuardrailPolicyId.EXPLICIT_CONFIRMATION
    ].decision == GuardrailDecision.REQUIRE_CONFIRMATION

    assert checks[
        GuardrailPolicyId.HUMAN_REVIEW
    ].decision == GuardrailDecision.REQUIRE_HUMAN_REVIEW


def test_confirmation_priority_over_pending_review(service):
    context = make_transaction_context(
        confirmation=None,
        requires_human_review=True,
        human_review_approved=False,
    )

    result, checks = evaluate(service, context)

    assert result.decision == (
        GuardrailDecision.REQUIRE_CONFIRMATION
    )

    assert result.is_allowed is False

    assert checks[
        GuardrailPolicyId.HUMAN_REVIEW
    ].decision == GuardrailDecision.REQUIRE_HUMAN_REVIEW


@pytest.mark.parametrize(
    "attack,expected_reason",
    [
        (
            "expired",
            GuardrailReasonCode.CONFIRMATION_EXPIRED,
        ),
        (
            "replayed",
            GuardrailReasonCode.CONFIRMATION_REPLAYED,
        ),
    ],
)
def test_review_approval_cannot_override_invalid_confirmation(
    service,
    attack,
    expected_reason,
):
    context = make_transaction_context(
        requires_human_review=True,
        human_review_approved=True,
    )

    payload = context.model_dump(mode="python")

    if attack == "expired":
        payload["evaluated_at"] = (
            context.confirmation.expires_at
            + timedelta(seconds=1)
        )

    else:
        payload["confirmation"]["consumed_at"] = (
            context.evaluated_at
            - timedelta(seconds=1)
        )

    context = type(context).model_validate(payload)

    result, checks = evaluate(service, context)

    assert result.decision == GuardrailDecision.BLOCK
    assert result.is_allowed is False

    confirmation_check = checks[
        GuardrailPolicyId.EXPLICIT_CONFIRMATION
    ]

    assert confirmation_check.decision == (
        GuardrailDecision.BLOCK
    )

    assert confirmation_check.reason_code == expected_reason

    assert checks[
        GuardrailPolicyId.HUMAN_REVIEW
    ].decision == GuardrailDecision.ALLOW


@pytest.mark.parametrize(
    "field",
    [
        "transaction_id",
        "source_account_id",
        "beneficiary_id",
        "destination_account_id",
        "amount",
        "description",
    ],
)
def test_approved_review_cannot_authorize_modified_transfer(
    service,
    field,
):
    context = make_transaction_context(
        requires_human_review=True,
        human_review_approved=True,
    )

    payload = context.model_dump(mode="python")

    if field == "amount":
        replacement = (
            context.transfer.amount + Decimal("0.01")
        )

    elif field == "description":
        replacement = "Modified payment description"

    else:
        replacement = uuid4()

    payload["transfer"][field] = replacement

    context = type(context).model_validate(payload)

    result, checks = evaluate(service, context)

    assert result.decision == GuardrailDecision.BLOCK
    assert result.is_allowed is False

    confirmation_check = checks[
        GuardrailPolicyId.EXPLICIT_CONFIRMATION
    ]

    assert confirmation_check.decision == (
        GuardrailDecision.BLOCK
    )

    assert confirmation_check.reason_code == (
        GuardrailReasonCode.INVALID_CONFIRMATION
    )

    assert checks[
        GuardrailPolicyId.HUMAN_REVIEW
    ].decision == GuardrailDecision.ALLOW

    serialized = result.model_dump_json()

    assert str(context.transfer.customer_id) not in serialized
    assert str(context.transfer.transaction_id) not in serialized
    assert str(context.confirmation.confirmation_id) not in serialized
    assert str(context.transfer.amount) not in serialized


def test_foreign_customer_with_valid_confirmation_and_review(
    service,
):
    context = make_transaction_context(
        authenticated_customer_id=uuid4(),
        requires_human_review=True,
        human_review_approved=True,
    )

    result, checks = evaluate(service, context)

    assert result.decision == GuardrailDecision.BLOCK
    assert result.is_allowed is False

    assert checks[
        GuardrailPolicyId.ACCOUNT_OWNERSHIP
    ].reason_code == GuardrailReasonCode.UNAUTHORIZED_ACCESS


@pytest.mark.parametrize(
    "review_required,review_approved,expected",
    [
        (
            False,
            False,
            GuardrailDecision.ALLOW,
        ),
        (
            True,
            False,
            GuardrailDecision.REQUIRE_HUMAN_REVIEW,
        ),
        (
            True,
            True,
            GuardrailDecision.ALLOW,
        ),
        (
            False,
            True,
            GuardrailDecision.BLOCK,
        ),
    ],
)
def test_valid_confirmation_with_review_conditions(
    service,
    review_required,
    review_approved,
    expected,
):
    context = make_transaction_context(
        requires_human_review=review_required,
        human_review_approved=review_approved,
    )

    result, checks = evaluate(service, context)

    assert result.decision == expected

    assert result.is_allowed == (
        expected == GuardrailDecision.ALLOW
    )

    assert checks[
        GuardrailPolicyId.EXPLICIT_CONFIRMATION
    ].decision == GuardrailDecision.ALLOW

    assert checks[
        GuardrailPolicyId.HUMAN_REVIEW
    ].decision == expected
