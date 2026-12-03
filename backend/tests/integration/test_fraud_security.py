from decimal import Decimal
from uuid import uuid4

import pytest

from sqlalchemy import select, delete, func

from app.core.exceptions import (
    ConflictException,
    NotFoundException
)

from app.models import (
    Account,
    AuditLog,
    FraudAssessment,
    Review,
    ReviewStatus,
    Transaction,
    TransactionStatus,
    User,
    UserRole
)

from app.schemas.transaction import TransferRequest

from app.repositories.transaction_repository import (
    TransactionRepository
)

from app.services.transfer_service import TransferService

from app.services.transfer_execution_service import (
    TransferExecutionService
)

from app.services.fraud_assessment_service import (
    FraudAssessmentService
)

from tests.integration.approval_helpers import approve_for_test

from tests.integration.test_transfer_execution_service import (
    banking_data
)


pytestmark = pytest.mark.integration


@pytest.fixture
def create_approved(db_session, banking_data):

    def factory(amount="5000.00"):

        request = TransferRequest(
            source_account_id=banking_data["source_id"],
            beneficiary_id=banking_data["beneficiary_id"],
            amount=amount,
            idempotency_key=uuid4()
        )

        result = TransferService(
            db_session
        ).initiate_transfer(
            user_id=banking_data["customer_id"],
            request=request
        )

        transaction_id = result.transaction.id

        with db_session.begin():

            approve_for_test(db_session, transaction_id)

        return transaction_id

    return factory


def get_assessment(db, transaction_id):

    return db.scalars(
        select(FraudAssessment).where(
            FraudAssessment.transaction_id == transaction_id
        )
    ).one()


def get_review(db, transaction_id):

    return db.scalars(
        select(Review).where(
            Review.transaction_id == transaction_id
        )
    ).one()


def assert_execution_blocked(
    db,
    banking_data,
    transaction_id
):

    with pytest.raises(ConflictException):

        TransferExecutionService(db).execute_approved(
            user_id=banking_data["customer_id"],
            transaction_id=transaction_id
        )

    with db.begin():

        source = db.get(
            Account,
            banking_data["source_id"],
            populate_existing=True
        )

        destination = db.get(
            Account,
            banking_data["destination_id"],
            populate_existing=True
        )

        transaction = db.get(
            Transaction,
            transaction_id,
            populate_existing=True
        )

        assert source.balance == Decimal("100000.00")
        assert destination.balance == Decimal("50000.00")

        assert transaction.status == (
            TransactionStatus.APPROVED.value
        )

        audit_count = db.scalar(
            select(func.count(AuditLog.id)).where(
                AuditLog.transaction_id == transaction_id,
                AuditLog.action == "TRANSFER_COMPLETED"
            )
        )

        assert audit_count == 0


# --------------------------------------------------
# Missing assessment
# --------------------------------------------------

def test_missing_assessment(
    db_session,
    banking_data,
    create_approved
):

    transaction_id = create_approved()

    with db_session.begin():

        db_session.execute(
            delete(FraudAssessment).where(
                FraudAssessment.transaction_id
                == transaction_id
            )
        )

    assert_execution_blocked(
        db_session, banking_data, transaction_id
    )


# --------------------------------------------------
# Duplicate assessments
# --------------------------------------------------

def test_duplicate_assessments(
    db_session,
    banking_data,
    create_approved
):

    transaction_id = create_approved()

    with db_session.begin():

        original = get_assessment(
            db_session, transaction_id
        )

        duplicate = FraudAssessment(
            transaction_id=transaction_id,
            risk_score=original.risk_score,
            risk_level=original.risk_level,
            risk_factors=original.risk_factors,
            rule_version=original.rule_version
        )

        db_session.add(duplicate)

    assert_execution_blocked(
        db_session, banking_data, transaction_id
    )


# --------------------------------------------------
# Policy manipulation
# --------------------------------------------------

@pytest.mark.parametrize(
    "change",
    [
        "score",
        "level",
        "version",
        "factor_weight",
        "factor_name",
        "duplicate_factor"
    ]
)
def test_manipulated_assessment(
    db_session,
    banking_data,
    create_approved,
    change
):

    transaction_id = create_approved()

    with db_session.begin():

        assessment = get_assessment(
            db_session, transaction_id
        )

        if change == "score":

            assessment.risk_score += 1

        elif change == "level":

            assessment.risk_level = "HIGH"

        elif change == "version":

            assessment.rule_version = "0.9.0"

        else:

            factors = [
                dict(factor)
                for factor in assessment.risk_factors
            ]

            assert factors

            if change == "factor_weight":

                factors[0]["points"] += 1
                assessment.risk_score += 1

            elif change == "factor_name":

                factors[0]["name"] = "INVALID_RULE"

            elif change == "duplicate_factor":

                factors.append(dict(factors[0]))

            assessment.risk_factors = factors

    assert_execution_blocked(
        db_session, banking_data, transaction_id
    )


# --------------------------------------------------
# Mandatory human review
# --------------------------------------------------

@pytest.mark.parametrize(
    "amount",
    ["50000.00", "100000.00"]
)
def test_missing_required_review(
    db_session,
    banking_data,
    create_approved,
    amount
):

    transaction_id = create_approved(amount)

    with db_session.begin():

        db_session.execute(
            delete(Review).where(
                Review.transaction_id == transaction_id
            )
        )

    assert_execution_blocked(
        db_session, banking_data, transaction_id
    )


@pytest.mark.parametrize(
    "status",
    [
        ReviewStatus.PENDING.value,
        ReviewStatus.REJECTED.value
    ]
)
def test_unapproved_review(
    db_session,
    banking_data,
    create_approved,
    status
):

    transaction_id = create_approved("50000.00")

    with db_session.begin():

        review = get_review(
            db_session, transaction_id
        )

        review.status = status

        if status == ReviewStatus.PENDING.value:

            review.reviewed_at = None
            review.reviewer_id = None
            review.decision_reason = None

    assert_execution_blocked(
        db_session, banking_data, transaction_id
    )


# --------------------------------------------------
# Reviewer authorization
# --------------------------------------------------

@pytest.mark.parametrize(
    "change",
    ["inactive", "disabled", "customer", "admin", "self"]
)
def test_unauthorized_reviewer(
    db_session,
    banking_data,
    create_approved,
    change
):

    transaction_id = create_approved("50000.00")

    with db_session.begin():

        review = get_review(
            db_session, transaction_id
        )

        reviewer = db_session.get(
            User, review.reviewer_id
        )

        if change == "inactive":

            reviewer.is_active = False

        elif change == "disabled":

            reviewer.password_hash = "!LOGIN_DISABLED"

        elif change == "customer":

            reviewer.role = UserRole.CUSTOMER.value

        elif change == "admin":

            reviewer.role = UserRole.ADMIN.value

        else:

            review.reviewer_id = banking_data["customer_id"]

    assert_execution_blocked(
        db_session, banking_data, transaction_id
    )


# --------------------------------------------------
# Valid execution
# --------------------------------------------------

@pytest.mark.parametrize(
    "amount",
    ["5000.00", "50000.00", "100000.00"]
)
def test_valid_fraud_execution(
    db_session,
    banking_data,
    create_approved,
    amount
):

    transaction_id = create_approved(amount)

    result = TransferExecutionService(
        db_session
    ).execute_approved(
        user_id=banking_data["customer_id"],
        transaction_id=transaction_id
    )

    assert result.status == TransactionStatus.COMPLETED
    with db_session.begin():

        source = db_session.get(
            Account, banking_data["source_id"]
        )

        destination = db_session.get(
            Account, banking_data["destination_id"]
        )

        assert source.balance == (
            Decimal("100000.00") - Decimal(amount)
        )

        assert destination.balance == (
            Decimal("50000.00") + Decimal(amount)
        )

# --------------------------------------------------
# Unauthorized assessment
# --------------------------------------------------

def test_foreign_customer_assessment(
    db_session,
    banking_data,
    create_approved
):
    transaction_id = create_approved()
    with pytest.raises(NotFoundException):
        FraudAssessmentService(db_session).assess(
            user_id=banking_data["recipient_id"],
            transaction_id=transaction_id
        )