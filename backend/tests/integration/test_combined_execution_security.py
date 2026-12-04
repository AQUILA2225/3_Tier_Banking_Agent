
from decimal import Decimal

import pytest
from sqlalchemy import select

from app.core.exceptions import (
    ConflictException,
    NotFoundException,
)

from app.models import (
    Account,
    AuditLog,
    FraudAssessment,
    Review,
    Transaction,
    TransactionStatus,
    TransferConfirmation,
    User,
)

from app.services.transfer_execution_service import (
    TransferExecutionService,
)

from tests.integration.approval_helpers import (
    approve_for_test,
)

from tests.integration.test_transfer_confirmation_workflow import (
    transfer,
    prepared_transfer,
    service,
    initiate,
    issue,
    confirm,
)


pytestmark = pytest.mark.integration


@pytest.fixture
def execution(db_session):
    return TransferExecutionService(db_session)


@pytest.fixture
def reviewed_transfer(
    db_session,
    service,
    prepared_transfer,
):
    result = initiate(
        service,
        prepared_transfer,
        amount=Decimal("90000.00"),
    )

    transaction_id = result.transaction.id

    evidence = issue(
        service,
        prepared_transfer,
        transaction_id,
    )

    response = confirm(
        service,
        prepared_transfer,
        transaction_id,
        evidence.confirmation_id,
    )

    assert response.status == (
        TransactionStatus.PENDING_REVIEW
    )

    return (
        prepared_transfer,
        transaction_id,
        evidence.confirmation_id,
    )


def get_review(db, transaction_id):
    return db.scalars(
        select(Review).where(
            Review.transaction_id == transaction_id
        )
    ).one()


def get_assessment(db, transaction_id):
    return db.scalars(
        select(FraudAssessment).where(
            FraudAssessment.transaction_id
            == transaction_id
        )
    ).one()


def execution_audits(db, transaction_id):
    return db.scalars(
        select(AuditLog).where(
            AuditLog.transaction_id == transaction_id,
            AuditLog.action == "TRANSFER_COMPLETED",
        )
    ).all()


def assert_no_financial_execution(
    db,
    snapshot,
    transaction_id,
):
    assert not db.in_transaction()

    with db.begin():
        source = db.get(
            Account,
            snapshot.source_account_id,
        )

        destination = db.get(
            Account,
            snapshot.destination_account_id,
        )

        transaction = db.get(
            Transaction,
            transaction_id,
        )

        db.refresh(source)
        db.refresh(destination)
        db.refresh(transaction)

        assert source.balance == Decimal("100000.00")
        assert destination.balance == Decimal("10000.00")

        assert transaction.status == (
            TransactionStatus.APPROVED.value
        )

        assert not execution_audits(
            db,
            transaction_id,
        )


@pytest.mark.parametrize(
    "attack",
    [
        "pending_review",
        "missing_review",
        "outdated_assessment",
    ],
)
def test_forged_approval_cannot_bypass_fraud_security(
    db_session,
    execution,
    reviewed_transfer,
    attack,
):
    snapshot, transaction_id, confirmation_id = (
        reviewed_transfer
    )

    with db_session.begin():
        transaction = db_session.get(
            Transaction,
            transaction_id,
        )

        evidence = db_session.get(
            TransferConfirmation,
            confirmation_id,
        )

        assert evidence.consumed_at is not None

        # Simulate unauthorized modification of
        # persisted transaction status in the test DB.
        transaction.status = (
            TransactionStatus.APPROVED.value
        )

        if attack == "missing_review":
            db_session.delete(
                get_review(
                    db_session,
                    transaction_id,
                )
            )

        elif attack == "outdated_assessment":
            assessment = get_assessment(
                db_session,
                transaction_id,
            )

            assessment.rule_version = "0.0.1"

    with pytest.raises(ConflictException):
        execution.execute_approved(
            user_id=snapshot.customer_id,
            transaction_id=transaction_id,
        )

    assert_no_financial_execution(
        db_session,
        snapshot,
        transaction_id,
    )


@pytest.mark.parametrize(
    "attack",
    [
        "inactive_reviewer",
        "changed_reviewer_role",
        "disabled_reviewer",
        "invalid_confirmation",
        "modified_amount",
    ],
)
def test_valid_review_cannot_override_other_security_layers(
    db_session,
    execution,
    reviewed_transfer,
    attack,
):
    snapshot, transaction_id, confirmation_id = (
        reviewed_transfer
    )

    with db_session.begin():
        approve_for_test(
            db_session,
            transaction_id,
        )

        review = get_review(
            db_session,
            transaction_id,
        )

        assert review.status == "APPROVED"

        reviewer = db_session.get(
            User,
            review.reviewer_id,
        )

        if attack == "inactive_reviewer":
            reviewer.is_active = False

        elif attack == "changed_reviewer_role":
            reviewer.role = "ADMIN"

        elif attack == "disabled_reviewer":
            reviewer.password_hash = "!LOGIN_DISABLED"

        elif attack == "invalid_confirmation":
            evidence = db_session.get(
                TransferConfirmation,
                confirmation_id,
            )

            evidence.consumed_at = None

        elif attack == "modified_amount":
            transaction = db_session.get(
                Transaction,
                transaction_id,
            )

            transaction.amount = Decimal("90000.01")

    with pytest.raises(ConflictException):
        execution.execute_approved(
            user_id=snapshot.customer_id,
            transaction_id=transaction_id,
        )

    assert_no_financial_execution(
        db_session,
        snapshot,
        transaction_id,
    )


def test_foreign_customer_cannot_execute_reviewed_transfer(
    db_session,
    execution,
    reviewed_transfer,
):
    snapshot, transaction_id, _ = reviewed_transfer

    with db_session.begin():
        approve_for_test(
            db_session,
            transaction_id,
        )

        destination = db_session.get(
            Account,
            snapshot.destination_account_id,
        )

        foreign_customer_id = destination.user_id

        assert foreign_customer_id != snapshot.customer_id

    with pytest.raises(NotFoundException):
        execution.execute_approved(
            user_id=foreign_customer_id,
            transaction_id=transaction_id,
        )

    assert_no_financial_execution(
        db_session,
        snapshot,
        transaction_id,
    )


def test_authorized_reviewed_transfer_executes_only_once(
    db_session,
    execution,
    reviewed_transfer,
):
    snapshot, transaction_id, confirmation_id = (
        reviewed_transfer
    )

    with db_session.begin():
        approve_for_test(
            db_session,
            transaction_id,
        )

    first = execution.execute_approved(
        user_id=snapshot.customer_id,
        transaction_id=transaction_id,
    )

    replay = execution.execute_approved(
        user_id=snapshot.customer_id,
        transaction_id=transaction_id,
    )

    assert first.status == TransactionStatus.COMPLETED
    assert replay.status == TransactionStatus.COMPLETED
    assert first.id == replay.id

    with db_session.begin():
        source = db_session.get(
            Account,
            snapshot.source_account_id,
        )

        destination = db_session.get(
            Account,
            snapshot.destination_account_id,
        )

        evidence = db_session.get(
            TransferConfirmation,
            confirmation_id,
        )

        assert source.balance == Decimal("10000.00")
        assert destination.balance == Decimal("100000.00")

        assert evidence.consumed_at is not None

        assert len(
            execution_audits(
                db_session,
                transaction_id,
            )
        ) == 1
