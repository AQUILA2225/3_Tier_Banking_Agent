from datetime import datetime, timedelta, timezone
from decimal import Decimal
from unittest.mock import patch
from uuid import uuid4

import pytest

from sqlalchemy import func, select

from app.core.exceptions import ConflictException

from app.models import (
    Account,
    AuditLog,
    FraudAssessment,
    Review,
    Transaction,
    TransactionStatus,
    TransferConfirmation,
)

from app.schemas.transaction import TransferRequest

from app.schemas.guardrail import (
    GuardrailCheckResult,
    GuardrailDecision,
    GuardrailEvaluationResult,
    GuardrailPolicyId,
    GuardrailReasonCode,
    GuardrailStage,
)

from app.services.transfer_service import TransferService

from tests.integration.test_transfer_confirmation_repository import (
    transfer,
)


pytestmark = pytest.mark.integration


@pytest.fixture
def service(db_session):

    return TransferService(db_session)


@pytest.fixture
def prepared_transfer(db_session, transfer):

    # Ensure the beneficiary is not considered new.

    from app.models import Beneficiary

    beneficiary = db_session.get(
        Beneficiary,
        transfer.beneficiary_id,
    )

    beneficiary.created_at = (
        datetime.now(timezone.utc)
        - timedelta(days=30)
    )

    db_session.commit()

    return transfer


def initiate(
    service,
    transfer,
    *,
    amount=Decimal("1000.00"),
    idempotency_key=None,
):

    request = TransferRequest(
        source_account_id=transfer.source_account_id,
        beneficiary_id=transfer.beneficiary_id,
        amount=amount,
        idempotency_key=idempotency_key or uuid4(),
        description="Workflow test transfer",
    )

    return service.initiate_transfer(
        user_id=transfer.customer_id,
        request=request,
    )


def issue(service, transfer, transaction_id):

    return service.issue_confirmation(
        user_id=transfer.customer_id,
        transaction_id=transaction_id,
    )


def confirm(
    service,
    transfer,
    transaction_id,
    confirmation_id,
):

    return service.confirm_transfer(
        user_id=transfer.customer_id,
        transaction_id=transaction_id,
        confirmation_id=confirmation_id,
    )


def count_confirmations(db, transaction_id):

    return db.scalar(
        select(func.count(TransferConfirmation.id))
        .where(
            TransferConfirmation.transaction_id
            == transaction_id
        )
    )


def get_confirmation(db, confirmation_id):

    return db.get(
        TransferConfirmation,
        confirmation_id,
    )


# --------------------------------------------------
# Transfer initiation
# --------------------------------------------------


def test_initiation_creates_confirmation(
    db_session,
    service,
    prepared_transfer,
):

    result = initiate(service, prepared_transfer)

    with db_session.begin():

        assert count_confirmations(
            db_session,
            result.transaction.id,
        ) == 1

        confirmation = db_session.scalar(
            select(TransferConfirmation)
            .where(
                TransferConfirmation.transaction_id
                == result.transaction.id
            )
        )

        assert confirmation.confirmed_at is None
        assert confirmation.consumed_at is None

        assert confirmation.amount == (
            result.transaction.amount
        )


def test_idempotent_initiation_does_not_duplicate_confirmation(
    db_session,
    service,
    prepared_transfer,
):

    key = uuid4()

    first = initiate(
        service,
        prepared_transfer,
        idempotency_key=key,
    )

    second = initiate(
        service,
        prepared_transfer,
        idempotency_key=key,
    )

    assert first.created is True
    assert second.created is False

    assert (
        first.transaction.id
        == second.transaction.id
    )

    with db_session.begin():

        assert count_confirmations(
            db_session,
            first.transaction.id,
        ) == 1


def test_initiation_rollback_when_confirmation_fails(
    db_session,
    service,
    prepared_transfer,
):

    key = uuid4()

    with patch.object(
        service.confirmation,
        "issue_in_transaction",
        side_effect=RuntimeError("Issuance failed."),
    ):

        with pytest.raises(RuntimeError):

            initiate(
                service,
                prepared_transfer,
                idempotency_key=key,
            )

    with db_session.begin():

        transaction = db_session.scalar(
            select(Transaction)
            .where(
                Transaction.initiated_by
                == prepared_transfer.customer_id,

                Transaction.idempotency_key == key,
            )
        )

        assert transaction is None


# --------------------------------------------------
# Low-risk confirmation workflow
# --------------------------------------------------


def test_low_risk_confirmation_approves_transaction(
    db_session,
    service,
    prepared_transfer,
):

    result = initiate(
        service,
        prepared_transfer,
        amount=Decimal("1000.00"),
    )

    assert result.transaction.status == (
        TransactionStatus.PENDING
    )

    evidence = issue(
        service,
        prepared_transfer,
        result.transaction.id,
    )

    response = confirm(
        service,
        prepared_transfer,
        result.transaction.id,
        evidence.confirmation_id,
    )

    assert response.status == TransactionStatus.APPROVED

    with db_session.begin():

        confirmation = get_confirmation(
            db_session,
            evidence.confirmation_id,
        )

        assert confirmation.confirmed_at is not None
        assert confirmation.consumed_at is not None

        assert (
            confirmation.confirmed_at
            <= confirmation.consumed_at
            < confirmation.expires_at
        )


def test_confirmation_does_not_move_funds(
    db_session,
    service,
    prepared_transfer,
):

    result = initiate(service, prepared_transfer)

    evidence = issue(
        service,
        prepared_transfer,
        result.transaction.id,
    )

    confirm(
        service,
        prepared_transfer,
        result.transaction.id,
        evidence.confirmation_id,
    )

    with db_session.begin():

        source = db_session.get(
            Account,
            prepared_transfer.source_account_id,
        )

        destination = db_session.get(
            Account,
            prepared_transfer.destination_account_id,
        )

        assert source.balance == Decimal("100000.00")
        assert destination.balance == Decimal("10000.00")


# --------------------------------------------------
# Mandatory human review
# --------------------------------------------------


def test_high_risk_confirmation_preserves_review(
    db_session,
    service,
    prepared_transfer,
):

    result = initiate(
        service,
        prepared_transfer,
        amount=Decimal("90000.00"),
    )

    assert result.transaction.status == (
        TransactionStatus.PENDING_REVIEW
    )

    evidence = issue(
        service,
        prepared_transfer,
        result.transaction.id,
    )

    response = confirm(
        service,
        prepared_transfer,
        result.transaction.id,
        evidence.confirmation_id,
    )

    assert response.status == (
        TransactionStatus.PENDING_REVIEW
    )

    with db_session.begin():

        confirmation = get_confirmation(
            db_session,
            evidence.confirmation_id,
        )

        assert confirmation.consumed_at is not None

        review = db_session.scalar(
            select(Review)
            .where(
                Review.transaction_id
                == result.transaction.id
            )
        )

        assert review.status == "PENDING"
        assert review.reviewer_id is None
        assert review.reviewed_at is None


# --------------------------------------------------
# Replay protection
# --------------------------------------------------


def test_duplicate_workflow_confirmation_blocked(
    service,
    prepared_transfer,
):

    result = initiate(service, prepared_transfer)

    evidence = issue(
        service,
        prepared_transfer,
        result.transaction.id,
    )

    confirm(
        service,
        prepared_transfer,
        result.transaction.id,
        evidence.confirmation_id,
    )

    with pytest.raises(ConflictException):

        confirm(
            service,
            prepared_transfer,
            result.transaction.id,
            evidence.confirmation_id,
        )


def test_confirmation_from_another_transaction_blocked(
    service,
    prepared_transfer,
):

    first = initiate(service, prepared_transfer)
    second = initiate(service, prepared_transfer)

    evidence = issue(
        service,
        prepared_transfer,
        first.transaction.id,
    )

    with pytest.raises(ConflictException):

        confirm(
            service,
            prepared_transfer,
            second.transaction.id,
            evidence.confirmation_id,
        )


# --------------------------------------------------
# Fail-closed guardrail behavior
# --------------------------------------------------


def test_guardrail_block_rolls_back_confirmation(
    db_session,
    service,
    prepared_transfer,
):

    result = initiate(service, prepared_transfer)

    evidence = issue(
        service,
        prepared_transfer,
        result.transaction.id,
    )

    check = GuardrailCheckResult(
        policy_id=GuardrailPolicyId.FAIL_CLOSED,
        stage=GuardrailStage.TRANSACTION,
        decision=GuardrailDecision.BLOCK,
        reason_code=GuardrailReasonCode.GUARDRAIL_UNAVAILABLE,
        policy_version="1.0.0",
    )

    blocked = GuardrailEvaluationResult(
        stage=GuardrailStage.TRANSACTION,
        decision=GuardrailDecision.BLOCK,
        policy_version="1.0.0",
        checks=(check,),
    )

    with patch.object(
        service.workflow.guardrails,
        "evaluate_transaction",
        return_value=blocked,
    ), patch(
        "app.services.transfer_service.GuardrailAuditService.record_independent",
        side_effect=lambda record: record.event_id,
    ) as rejection_audit:

        with pytest.raises(ConflictException):

            confirm(
                service,
                prepared_transfer,
                result.transaction.id,
                evidence.confirmation_id,
            )

    rejection_audit.assert_called_once()

    with db_session.begin():

        confirmation = get_confirmation(
            db_session,
            evidence.confirmation_id,
        )

        assert confirmation.confirmed_at is None
        assert confirmation.consumed_at is None

        transaction = db_session.get(
            Transaction,
            result.transaction.id,
        )

        assert transaction.status == (
            TransactionStatus.PENDING.value
        )


def test_missing_fraud_assessment_blocks_confirmation(
    db_session,
    service,
    prepared_transfer,
):

    result = initiate(service, prepared_transfer)

    evidence = issue(
        service,
        prepared_transfer,
        result.transaction.id,
    )

    with db_session.begin():

        assessment = db_session.scalar(
            select(FraudAssessment)
            .where(
                FraudAssessment.transaction_id
                == result.transaction.id
            )
        )

        db_session.delete(assessment)

    with pytest.raises(ConflictException):

        confirm(
            service,
            prepared_transfer,
            result.transaction.id,
            evidence.confirmation_id,
        )

    with db_session.begin():

        confirmation = get_confirmation(
            db_session,
            evidence.confirmation_id,
        )

        assert confirmation.confirmed_at is None
        assert confirmation.consumed_at is None


# --------------------------------------------------
# Atomic rollback
# --------------------------------------------------


def test_approval_failure_rolls_back_consumption(
    db_session,
    service,
    prepared_transfer,
):

    result = initiate(service, prepared_transfer)

    evidence = issue(
        service,
        prepared_transfer,
        result.transaction.id,
    )

    with patch.object(
        service.workflow.transactions,
        "update_status",
        side_effect=RuntimeError("Approval failed."),
    ):

        with pytest.raises(RuntimeError):

            confirm(
                service,
                prepared_transfer,
                result.transaction.id,
                evidence.confirmation_id,
            )

    with db_session.begin():

        confirmation = get_confirmation(
            db_session,
            evidence.confirmation_id,
        )

        assert confirmation.confirmed_at is None
        assert confirmation.consumed_at is None

        transaction = db_session.get(
            Transaction,
            result.transaction.id,
        )

        assert transaction.status == (
            TransactionStatus.PENDING.value
        )


# --------------------------------------------------
# Audit verification
# --------------------------------------------------


def test_confirmation_acceptance_audit(
    db_session,
    service,
    prepared_transfer,
):

    result = initiate(service, prepared_transfer)

    evidence = issue(
        service,
        prepared_transfer,
        result.transaction.id,
    )

    request_id = uuid4()

    service.confirm_transfer(
        user_id=prepared_transfer.customer_id,
        transaction_id=result.transaction.id,
        confirmation_id=evidence.confirmation_id,
        request_id=request_id,
    )

    with db_session.begin():

        audit = db_session.execute(
            select(AuditLog)
            .where(
                AuditLog.transaction_id
                == result.transaction.id,

                AuditLog.action
                == "TRANSFER_CONFIRMATION_ACCEPTED",
            )
        ).scalar_one()

        assert audit.user_id == prepared_transfer.customer_id

        assert audit.entity_id == evidence.confirmation_id

        assert audit.request_id == request_id

        assert audit.event_details["decision"] == "ALLOW"

        assert (
            audit.event_details["status"]
            == TransactionStatus.APPROVED.value
        )