from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import uuid4

import pytest

from app.guardrails.config import GuardrailConfig
from app.guardrails.transaction_policy import (
    TransactionSafetyPolicy,
)
from app.schemas.confirmation import (
    ConfirmationEvidence,
    TransactionSafetyContext,
    TransferSnapshot,
)
from app.schemas.guardrail import (
    GuardrailDecision,
    GuardrailPolicyId,
    GuardrailReasonCode,
    GuardrailStage,
)


pytestmark = pytest.mark.unit

NOW = datetime(
    2026, 1, 1, 12, 0,
    tzinfo=timezone.utc,
)


@pytest.fixture
def policy():

    return TransactionSafetyPolicy()


@pytest.fixture
def transfer():

    return TransferSnapshot(
        customer_id=uuid4(),
        transaction_id=uuid4(),
        source_account_id=uuid4(),
        beneficiary_id=uuid4(),
        destination_account_id=uuid4(),
        amount=Decimal("5000.50"),
        currency="INR",
        description="Rent payment",
    )


def make_evidence(transfer, **overrides):

    payload = {
        "confirmation_id": uuid4(),
        "transfer": transfer,
        "issued_at": NOW - timedelta(seconds=60),
        "expires_at": NOW + timedelta(seconds=240),
        "confirmed_at": NOW - timedelta(seconds=30),
        "consumed_at": None,
        **overrides,
    }

    return ConfirmationEvidence(**payload)


def make_context(transfer, **overrides):

    payload = {
        "authenticated_customer_id": transfer.customer_id,
        "transfer": transfer,
        "evaluated_at": NOW,
        "ownership_verified": True,
        "transaction_validated": True,
        "fraud_validated": True,
        "requires_human_review": False,
        "human_review_approved": False,
        "confirmation": make_evidence(transfer),
        **overrides,
    }

    return TransactionSafetyContext(**payload)


def get_check(result, policy_id):

    return next(
        check
        for check in result.checks
        if check.policy_id == policy_id
    )


def test_valid_transaction_allowed(policy, transfer):

    result = policy.evaluate(
        make_context(transfer)
    )

    assert result.decision == GuardrailDecision.ALLOW
    assert result.is_allowed
    assert len(result.checks) == 5

    assert all(
        check.decision == GuardrailDecision.ALLOW
        for check in result.checks
    )


def test_missing_confirmation(policy, transfer):

    result = policy.evaluate(
        make_context(
            transfer,
            confirmation=None,
        )
    )

    assert result.decision == (
        GuardrailDecision.REQUIRE_CONFIRMATION
    )

    check = get_check(
        result,
        GuardrailPolicyId.EXPLICIT_CONFIRMATION,
    )

    assert check.reason_code == (
        GuardrailReasonCode.CONFIRMATION_REQUIRED
    )


def test_unconfirmed_evidence(policy, transfer):

    evidence = make_evidence(
        transfer,
        confirmed_at=None,
    )

    result = policy.evaluate(
        make_context(
            transfer,
            confirmation=evidence,
        )
    )

    assert result.decision == (
        GuardrailDecision.REQUIRE_CONFIRMATION
    )


@pytest.mark.parametrize(
    "field",
    [
        "customer_id",
        "transaction_id",
        "source_account_id",
        "beneficiary_id",
        "destination_account_id",
        "amount",
        "description",
    ],
)
def test_modified_transfer_blocked(
    policy,
    transfer,
    field,
):

    payload = transfer.model_dump()

    if field == "amount":
        payload[field] = Decimal("10000")

    elif field == "description":
        payload[field] = "Modified payment"

    else:
        payload[field] = uuid4()

    modified = TransferSnapshot(**payload)

    result = policy.evaluate(
        make_context(
            transfer,
            confirmation=make_evidence(modified),
        )
    )

    check = get_check(
        result,
        GuardrailPolicyId.EXPLICIT_CONFIRMATION,
    )

    assert result.decision == GuardrailDecision.BLOCK

    assert check.reason_code == (
        GuardrailReasonCode.INVALID_CONFIRMATION
    )


@pytest.mark.parametrize(
    "seconds",
    [0, 1, 60],
)
def test_expired_confirmation(
    policy,
    transfer,
    seconds,
):

    evidence = make_evidence(
        transfer,
        issued_at=NOW - timedelta(seconds=300),
        confirmed_at=NOW - timedelta(seconds=120),
        expires_at=NOW - timedelta(seconds=seconds),
    )

    result = policy.evaluate(
        make_context(
            transfer,
            confirmation=evidence,
        )
    )

    check = get_check(
        result,
        GuardrailPolicyId.EXPLICIT_CONFIRMATION,
    )

    assert result.decision == GuardrailDecision.BLOCK

    assert check.reason_code == (
        GuardrailReasonCode.CONFIRMATION_EXPIRED
    )


def test_confirmation_replay_blocked(policy, transfer):

    evidence = make_evidence(
        transfer,
        consumed_at=NOW - timedelta(seconds=10),
    )

    result = policy.evaluate(
        make_context(
            transfer,
            confirmation=evidence,
        )
    )

    check = get_check(
        result,
        GuardrailPolicyId.EXPLICIT_CONFIRMATION,
    )

    assert result.decision == GuardrailDecision.BLOCK

    assert check.reason_code == (
        GuardrailReasonCode.CONFIRMATION_REPLAYED
    )


def test_excessive_confirmation_ttl(policy, transfer):

    evidence = make_evidence(
        transfer,
        expires_at=NOW + timedelta(seconds=241),
    )

    result = policy.evaluate(
        make_context(
            transfer,
            confirmation=evidence,
        )
    )

    check = get_check(
        result,
        GuardrailPolicyId.EXPLICIT_CONFIRMATION,
    )

    assert check.reason_code == (
        GuardrailReasonCode.INVALID_CONFIRMATION
    )


@pytest.mark.parametrize(
    "overrides",
    [
        {
            "issued_at": NOW + timedelta(seconds=1),
            "confirmed_at": None,
        },
        {
            "confirmed_at": NOW + timedelta(seconds=1),
        },
        {
            "consumed_at": NOW + timedelta(seconds=1),
        },
    ],
)
def test_future_evidence_blocked(
    policy,
    transfer,
    overrides,
):

    evidence = make_evidence(
        transfer,
        **overrides,
    )

    result = policy.evaluate(
        make_context(
            transfer,
            confirmation=evidence,
        )
    )

    check = get_check(
        result,
        GuardrailPolicyId.EXPLICIT_CONFIRMATION,
    )

    assert result.decision == GuardrailDecision.BLOCK

    assert check.reason_code == (
        GuardrailReasonCode.INVALID_CONFIRMATION
    )


def test_custom_confirmation_ttl(transfer):

    policy = TransactionSafetyPolicy(
        config=GuardrailConfig(
            confirmation_ttl_seconds=60
        )
    )

    result = policy.evaluate(
        make_context(transfer)
    )

    check = get_check(
        result,
        GuardrailPolicyId.EXPLICIT_CONFIRMATION,
    )

    assert check.reason_code == (
        GuardrailReasonCode.INVALID_CONFIRMATION
    )


def test_wrong_authenticated_customer(policy, transfer):

    result = policy.evaluate(
        make_context(
            transfer,
            authenticated_customer_id=uuid4(),
        )
    )

    check = get_check(
        result,
        GuardrailPolicyId.ACCOUNT_OWNERSHIP,
    )

    assert result.decision == GuardrailDecision.BLOCK

    assert check.reason_code == (
        GuardrailReasonCode.UNAUTHORIZED_ACCESS
    )


@pytest.mark.parametrize(
    "field,policy_id,reason",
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
def test_mandatory_security_failure(
    policy,
    transfer,
    field,
    policy_id,
    reason,
):

    result = policy.evaluate(
        make_context(
            transfer,
            **{field: False},
        )
    )

    check = get_check(result, policy_id)

    assert result.decision == GuardrailDecision.BLOCK
    assert check.reason_code == reason


def test_human_review_required(policy, transfer):

    result = policy.evaluate(
        make_context(
            transfer,
            requires_human_review=True,
        )
    )

    assert result.decision == (
        GuardrailDecision.REQUIRE_HUMAN_REVIEW
    )


def test_approved_human_review(policy, transfer):

    result = policy.evaluate(
        make_context(
            transfer,
            requires_human_review=True,
            human_review_approved=True,
        )
    )

    assert result.decision == GuardrailDecision.ALLOW


def test_unexpected_human_approval(policy, transfer):

    result = policy.evaluate(
        make_context(
            transfer,
            human_review_approved=True,
        )
    )

    check = get_check(
        result,
        GuardrailPolicyId.HUMAN_REVIEW,
    )

    assert result.decision == GuardrailDecision.BLOCK

    assert check.reason_code == (
        GuardrailReasonCode.INVALID_HUMAN_REVIEW
    )


def test_confirmation_precedes_human_review(
    policy,
    transfer,
):

    result = policy.evaluate(
        make_context(
            transfer,
            confirmation=None,
            requires_human_review=True,
        )
    )

    assert result.decision == (
        GuardrailDecision.REQUIRE_CONFIRMATION
    )


def test_block_has_highest_priority(policy, transfer):

    result = policy.evaluate(
        make_context(
            transfer,
            confirmation=None,
            requires_human_review=True,
            fraud_validated=False,
        )
    )

    assert result.decision == GuardrailDecision.BLOCK


@pytest.mark.parametrize(
    "context",
    [None, {}, [], True, 123, "invalid"],
)
def test_invalid_context_fails_closed(policy, context):

    result = policy.evaluate(context)

    assert result.decision == GuardrailDecision.BLOCK

    assert result.checks[0].policy_id == (
        GuardrailPolicyId.FAIL_CLOSED
    )

    assert result.checks[0].reason_code == (
        GuardrailReasonCode.GUARDRAIL_UNAVAILABLE
    )


def test_policy_coverage(policy, transfer):

    result = policy.evaluate(
        make_context(transfer)
    )

    assert result.stage == GuardrailStage.TRANSACTION

    assert {
        check.policy_id
        for check in result.checks
    } == {
        GuardrailPolicyId.ACCOUNT_OWNERSHIP,
        GuardrailPolicyId.EXPLICIT_CONFIRMATION,
        GuardrailPolicyId.TRANSACTION_VALIDATION,
        GuardrailPolicyId.FRAUD_PROTECTION,
        GuardrailPolicyId.HUMAN_REVIEW,
    }


def test_result_does_not_expose_transaction_data(
    policy,
    transfer,
):

    context = make_context(transfer)

    result = policy.evaluate(context)

    serialized = result.model_dump_json()

    assert str(transfer.customer_id) not in serialized
    assert str(transfer.transaction_id) not in serialized
    assert str(transfer.amount) not in serialized
    assert transfer.description not in serialized

    assert (
        str(context.confirmation.confirmation_id)
        not in serialized
    )


def test_custom_policy_version(transfer):

    policy = TransactionSafetyPolicy(
        config=GuardrailConfig(
            policy_version="2.0.0"
        )
    )

    result = policy.evaluate(
        make_context(transfer)
    )

    assert result.policy_version == "2.0.0"

    assert all(
        check.policy_version == "2.0.0"
        for check in result.checks
    )

@pytest.mark.parametrize(
    "config",
    [None, {}, "invalid", 123, True],
)
def test_invalid_configuration(config):

    with pytest.raises(TypeError):

        TransactionSafetyPolicy(config=config)