from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import uuid4

import pytest

from sqlalchemy import func, select

from app.models import (
    User,
    UserRole,
    Account,
    AccountType,
    AccountStatus,
    Beneficiary,
    Transaction,
    TransactionStatus,
    FraudAssessment,
    Review,
    ReviewStatus,
    AuditLog
)

from app.schemas.transaction import TransferRequest

from app.services.transfer_service import TransferService

from app.workflows.transfer_workflow import TransferWorkflow


pytestmark = pytest.mark.integration


# --------------------------------------------------
# Banking fixture
# --------------------------------------------------

@pytest.fixture
def banking_factory(db_session):

    def factory(
        *,
        amount="1000.00",
        balance="200000.00",
        beneficiary_age_hours=48
    ):

        def create_user():

            user = User(
                full_name="Workflow Test Customer",
                email=f"{uuid4().hex}@example.com",
                password_hash="test-only-password-hash",
                role=UserRole.CUSTOMER.value,
                is_active=True
            )

            db_session.add(user)
            db_session.flush()

            return user

        customer = create_user()
        recipient = create_user()

        def create_account(user, account_balance):

            account = Account(
                user_id=user.id,
                account_number=str(
                    uuid4().int % (10 ** 20)
                ).zfill(20),
                account_type=AccountType.SAVINGS.value,
                balance=Decimal(account_balance),
                currency="INR",
                status=AccountStatus.ACTIVE.value
            )

            db_session.add(account)
            db_session.flush()

            return account

        source = create_account(customer, balance)

        destination = create_account(
            recipient,
            "50000.00"
        )

        beneficiary = Beneficiary(
            user_id=customer.id,
            account_id=destination.id,
            nickname="Workflow recipient",
            is_active=True,
            created_at=(
                datetime.now(timezone.utc)
                - timedelta(hours=beneficiary_age_hours)
            )
        )

        db_session.add(beneficiary)
        db_session.flush()

        request = TransferRequest(
            source_account_id=source.id,
            beneficiary_id=beneficiary.id,
            amount=Decimal(amount),
            idempotency_key=uuid4(),
            description="Workflow integration test"
        )

        data = {
            "user_id": customer.id,
            "source_id": source.id,
            "destination_id": destination.id,
            "request": request,
            "balance": Decimal(balance)
        }

        db_session.commit()

        return data

    return factory


@pytest.fixture
def service(db_session):

    return TransferService(db_session)


# --------------------------------------------------
# Database verification helpers
# --------------------------------------------------

def get_record_counts(db_session, user_id):

    with db_session.begin():

        transaction_ids = select(
            Transaction.id
        ).where(
            Transaction.initiated_by == user_id
        )

        transactions = db_session.scalar(
            select(func.count(Transaction.id))
            .where(
                Transaction.initiated_by == user_id
            )
        )

        assessments = db_session.scalar(
            select(func.count(FraudAssessment.id))
            .where(
                FraudAssessment.transaction_id.in_(
                    transaction_ids
                )
            )
        )

        reviews = db_session.scalar(
            select(func.count(Review.id))
            .where(
                Review.transaction_id.in_(
                    transaction_ids
                )
            )
        )

        audits = db_session.scalar(
            select(func.count(AuditLog.id))
            .where(
                AuditLog.user_id == user_id
            )
        )

        return transactions, assessments, reviews, audits


# --------------------------------------------------
# Risk-based transaction routing
# --------------------------------------------------

@pytest.mark.parametrize(
    "amount, balance, age, score, status, review_count",
    [
        (
            "1000.00", "200000.00", 48,
            10, TransactionStatus.PENDING, 0
        ),
        (
            "50000.00", "200000.00", 48,
            35, TransactionStatus.PENDING_REVIEW, 1
        ),
        (
            "100000.00", "100000.00", 1,
            85, TransactionStatus.PENDING_REVIEW, 1
        )
    ]
)
def test_risk_based_transfer_routing(
    db_session,
    service,
    banking_factory,
    amount,
    balance,
    age,
    score,
    status,
    review_count
):

    data = banking_factory(
        amount=amount,
        balance=balance,
        beneficiary_age_hours=age
    )

    result = service.initiate_transfer(
        user_id=data["user_id"],
        request=data["request"]
    )

    assert result.created is True

    assert result.transaction.status == status

    with db_session.begin():

        assessment = db_session.scalars(
            select(FraudAssessment).where(
                FraudAssessment.transaction_id
                == result.transaction.id
            )
        ).one()

        assert assessment.risk_score == score

        reviews = db_session.scalars(
            select(Review).where(
                Review.transaction_id
                == result.transaction.id
            )
        ).all()

        assert len(reviews) == review_count

        if reviews:

            review = reviews[0]

            assert review.status == ReviewStatus.PENDING.value

            assert review.fraud_assessment_id == assessment.id

            assert review.reviewer_id is None

            assert review.reviewed_at is None


# --------------------------------------------------
# Balance and authorization safety
# --------------------------------------------------

@pytest.mark.parametrize(
    "amount",
    ["1000.00", "50000.00", "100000.00"]
)
def test_initiation_does_not_move_funds(
    db_session,
    service,
    banking_factory,
    amount
):

    data = banking_factory(amount=amount)

    result = service.initiate_transfer(
        user_id=data["user_id"],
        request=data["request"]
    )

    assert result.transaction.status not in (
        TransactionStatus.APPROVED,
        TransactionStatus.COMPLETED
    )

    with db_session.begin():

        source = db_session.get(
            Account,
            data["source_id"],
            populate_existing=True
        )

        destination = db_session.get(
            Account,
            data["destination_id"],
            populate_existing=True
        )

        assert source.balance == data["balance"]

        assert destination.balance == Decimal("50000.00")


# --------------------------------------------------
# Idempotency
# --------------------------------------------------

@pytest.mark.parametrize(
    "amount, expected_counts",
    [
        ("1000.00", (1, 1, 0, 2)),
        ("50000.00", (1, 1, 1, 3)),
        ("100000.00", (1, 1, 1, 3))
    ]
)
def test_idempotent_replay(
    db_session,
    service,
    banking_factory,
    amount,
    expected_counts
):

    data = banking_factory(amount=amount)

    first = service.initiate_transfer(
        user_id=data["user_id"],
        request=data["request"]
    )

    second = service.initiate_transfer(
        user_id=data["user_id"],
        request=data["request"]
    )

    assert first.created is True

    assert second.created is False

    assert first.transaction.id == second.transaction.id

    assert first.transaction.status == second.transaction.status

    assert get_record_counts(
        db_session,
        data["user_id"]
    ) == expected_counts


# --------------------------------------------------
# Audit logging
# --------------------------------------------------

def test_review_routing_audit(
    db_session,
    service,
    banking_factory
):

    data = banking_factory(amount="50000.00")

    request_id = uuid4()

    result = service.initiate_transfer(
        user_id=data["user_id"],
        request=data["request"],
        request_id=request_id
    )

    with db_session.begin():

        audits = db_session.scalars(
            select(AuditLog).where(
                AuditLog.transaction_id
                == result.transaction.id
            )
        ).all()

        assert {
            audit.action for audit in audits
        } == {
            "TRANSFER_INITIATED",
            "FRAUD_ASSESSMENT_CREATED",
            "TRANSFER_REVIEW_REQUIRED"
        }

        assert all(
            audit.request_id == request_id
            for audit in audits
        )

        review_audit = next(
            audit for audit in audits
            if audit.action == "TRANSFER_REVIEW_REQUIRED"
        )

        review = db_session.get(
            Review,
            review_audit.entity_id
        )

        assert review is not None

        assert review_audit.event_details["risk_score"] == 35

        assert review_audit.event_details["risk_level"] == "MEDIUM"

        assert review_audit.event_details["fraud_assessment_id"] == str(
            review.fraud_assessment_id
        )


# --------------------------------------------------
# Atomic rollback
# --------------------------------------------------

@pytest.mark.parametrize(
    "component, method",
    [
        ("context_builder", "build"),
        ("engine", "evaluate"),
        ("assessments", "create")
    ]
)
def test_fraud_failure_rolls_back_transfer(
    db_session,
    service,
    banking_factory,
    monkeypatch,
    component,
    method
):

    data = banking_factory(amount="50000.00")

    def fail(*args, **kwargs):

        raise RuntimeError("Simulated fraud failure.")

    monkeypatch.setattr(
        getattr(service.workflow.fraud, component),
        method,
        fail
    )

    with pytest.raises(
        RuntimeError,
        match="Simulated fraud failure"
    ):

        service.initiate_transfer(
            user_id=data["user_id"],
            request=data["request"]
        )

    assert get_record_counts(
        db_session,
        data["user_id"]
    ) == (0, 0, 0, 0)


def test_review_creation_failure_rolls_back(
    db_session,
    service,
    banking_factory,
    monkeypatch
):

    data = banking_factory(amount="50000.00")

    original_add = db_session.add

    def fail_on_review(instance, *args, **kwargs):

        if isinstance(instance, Review):

            raise RuntimeError("Simulated review failure.")

        return original_add(instance, *args, **kwargs)

    monkeypatch.setattr(
        db_session,
        "add",
        fail_on_review
    )

    with pytest.raises(
        RuntimeError,
        match="Simulated review failure"
    ):

        service.initiate_transfer(
            user_id=data["user_id"],
            request=data["request"]
        )

    assert get_record_counts(
        db_session,
        data["user_id"]
    ) == (0, 0, 0, 0)


def test_review_audit_failure_rolls_back(
    db_session,
    service,
    banking_factory,
    monkeypatch
):

    data = banking_factory(amount="50000.00")

    original_add = db_session.add

    def fail_on_audit(instance, *args, **kwargs):

        if (
            isinstance(instance, AuditLog)
            and instance.action == "TRANSFER_REVIEW_REQUIRED"
        ):

            raise RuntimeError("Simulated review audit failure.")

        return original_add(instance, *args, **kwargs)

    monkeypatch.setattr(
        db_session,
        "add",
        fail_on_audit
    )

    with pytest.raises(
        RuntimeError,
        match="Simulated review audit failure"
    ):

        service.initiate_transfer(
            user_id=data["user_id"],
            request=data["request"]
        )

    assert get_record_counts(
        db_session,
        data["user_id"]
    ) == (0, 0, 0, 0)


def test_retry_after_workflow_failure(
    db_session,
    service,
    banking_factory,
    monkeypatch
):

    data = banking_factory(amount="50000.00")

    def fail(*args, **kwargs):

        raise RuntimeError("Simulated workflow failure.")

    with monkeypatch.context() as patch:

        patch.setattr(
            service.workflow.fraud.engine,
            "evaluate",
            fail
        )

        with pytest.raises(RuntimeError):

            service.initiate_transfer(
                user_id=data["user_id"],
                request=data["request"]
            )

    result = service.initiate_transfer(
        user_id=data["user_id"],
        request=data["request"]
    )

    assert result.created is True

    assert result.transaction.status == (
        TransactionStatus.PENDING_REVIEW
    )

    assert get_record_counts(
        db_session,
        data["user_id"]
    ) == (1, 1, 1, 3)


# --------------------------------------------------
# Transaction boundary
# --------------------------------------------------

def test_workflow_requires_active_transaction(
    db_session
):

    db_session.rollback()

    workflow = TransferWorkflow(db_session)

    with pytest.raises(
        RuntimeError,
        match="active database transaction"
    ):

        workflow.process_pending_transfer(
            user_id=uuid4(),
            transaction_id=uuid4()
        )