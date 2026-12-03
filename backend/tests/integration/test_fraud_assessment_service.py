from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import uuid4

import pytest

from sqlalchemy import func, select

from app.core.exceptions import (
    ConflictException,
    NotFoundException,
    UnauthorizedException,
    ForbiddenException
)

from app.fraud.risk_config import DEFAULT_RISK_CONFIG

from app.fraud.risk_policy import (
    RiskDecision,
    InvalidRiskAssessmentError
)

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
    RiskLevel,
    AuditLog
)

from app.services.fraud_assessment_service import (
    FraudAssessmentService,
    FraudAssessmentOutcome
)


pytestmark = pytest.mark.integration


# --------------------------------------------------
# Banking data factory
# --------------------------------------------------

@pytest.fixture
def banking_factory(db_session):

    def factory(
        *,
        amount="1000.00",
        balance="200000.00",
        beneficiary_age_hours=48,
        status=TransactionStatus.PENDING,
        role=UserRole.CUSTOMER,
        is_active=True
    ):

        now = datetime.now(timezone.utc)

        customer = User(
            full_name="Fraud Service Customer",
            email=f"{uuid4().hex}@example.com",
            password_hash="test-only-password-hash",
            role=role.value,
            is_active=is_active
        )

        recipient = User(
            full_name="Fraud Service Recipient",
            email=f"{uuid4().hex}@example.com",
            password_hash="test-only-password-hash",
            role=UserRole.CUSTOMER.value,
            is_active=True
        )

        db_session.add_all([customer, recipient])
        db_session.flush()

        source = Account(
            user_id=customer.id,
            account_number=str(
                uuid4().int % (10 ** 20)
            ).zfill(20),
            account_type=AccountType.SAVINGS.value,
            balance=Decimal(balance),
            currency="INR",
            status=AccountStatus.ACTIVE.value
        )

        destination = Account(
            user_id=recipient.id,
            account_number=str(
                uuid4().int % (10 ** 20)
            ).zfill(20),
            account_type=AccountType.SAVINGS.value,
            balance=Decimal("50000.00"),
            currency="INR",
            status=AccountStatus.ACTIVE.value
        )

        db_session.add_all([source, destination])
        db_session.flush()

        beneficiary = Beneficiary(
            user_id=customer.id,
            account_id=destination.id,
            nickname="Fraud service recipient",
            is_active=True,
            created_at=now - timedelta(
                hours=beneficiary_age_hours
            )
        )

        db_session.add(beneficiary)
        db_session.flush()

        transaction = Transaction(
            initiated_by=customer.id,
            source_account_id=source.id,
            destination_account_id=destination.id,
            beneficiary_id=beneficiary.id,
            amount=Decimal(amount),
            currency="INR",
            status=status.value,
            idempotency_key=uuid4(),
            description="Fraud service integration test",
            failure_code=(
                "VALIDATION_FAILED"
                if status == TransactionStatus.FAILED
                else None
            ),
            created_at=now,
            updated_at=now,
            completed_at=(
                now
                if status == TransactionStatus.COMPLETED
                else None
            )
        )

        db_session.add(transaction)
        db_session.flush()

        data = {
            "user_id": customer.id,
            "recipient_id": recipient.id,
            "transaction_id": transaction.id,
            "source_id": source.id,
            "destination_id": destination.id
        }

        db_session.commit()

        return data

    return factory


@pytest.fixture
def banking_data(banking_factory):

    return banking_factory()


@pytest.fixture
def service(db_session):

    return FraudAssessmentService(db_session)


# --------------------------------------------------
# Database verification helper
# --------------------------------------------------

def count_records(db_session, transaction_id):

    with db_session.begin():

        assessments = db_session.scalar(
            select(func.count(FraudAssessment.id))
            .where(
                FraudAssessment.transaction_id
                == transaction_id
            )
        )

        audits = db_session.scalar(
            select(func.count(AuditLog.id))
            .where(
                AuditLog.transaction_id == transaction_id,
                AuditLog.action == "FRAUD_ASSESSMENT_CREATED"
            )
        )

        return assessments, audits


# --------------------------------------------------
# Successful risk assessments
# --------------------------------------------------

@pytest.mark.parametrize(
    "amount, balance, age, score, level, review",
    [
        (
            "1000.00", "200000.00", 48,
            10, RiskLevel.LOW, False
        ),
        (
            "50000.00", "200000.00", 48,
            35, RiskLevel.MEDIUM, True
        ),
        (
            "100000.00", "100000.00", 1,
            85, RiskLevel.HIGH, True
        )
    ]
)
def test_risk_assessment_levels(
    service,
    banking_factory,
    amount,
    balance,
    age,
    score,
    level,
    review
):

    data = banking_factory(
        amount=amount,
        balance=balance,
        beneficiary_age_hours=age
    )

    outcome = service.assess(
        user_id=data["user_id"],
        transaction_id=data["transaction_id"]
    )

    assert isinstance(
        outcome,
        FraudAssessmentOutcome
    )

    assert outcome.created is True

    assert outcome.assessment.risk_score == score

    assert outcome.assessment.risk_level == level

    assert outcome.decision.requires_human_review is review

    assert outcome.decision.target_status == (
        TransactionStatus.PENDING_REVIEW
        if review
        else TransactionStatus.PENDING
    )


def test_assessment_persisted(
    db_session,
    service,
    banking_data
):

    outcome = service.assess(
        user_id=banking_data["user_id"],
        transaction_id=banking_data["transaction_id"]
    )

    with db_session.begin():

        persisted = db_session.get(
            FraudAssessment,
            outcome.assessment.id
        )

        assert persisted is not None

        assert persisted.risk_score == 10

        assert persisted.rule_version == "1.0.0"

        assert persisted.risk_factors[0]["rule_id"] == "FR009"


def test_assessment_audit_event(
    db_session,
    service,
    banking_data
):

    request_id = uuid4()

    outcome = service.assess(
        user_id=banking_data["user_id"],
        transaction_id=banking_data["transaction_id"],
        request_id=request_id
    )

    with db_session.begin():

        audit = db_session.scalars(
            select(AuditLog).where(
                AuditLog.transaction_id
                == banking_data["transaction_id"],
                AuditLog.action
                == "FRAUD_ASSESSMENT_CREATED"
            )
        ).one()

        assert audit.user_id == banking_data["user_id"]

        assert audit.request_id == request_id

        assert audit.entity_id == outcome.assessment.id

        assert audit.entity_type == "FRAUD_ASSESSMENT"

        assert audit.event_details == {
            "category": "FRAUD_DETECTION",
            "risk_score": 10,
            "risk_level": "LOW",
            "rule_version": "1.0.0",
            "decision": "CONTINUE_VALIDATION",
            "requires_human_review": False,
            "triggered_rules": ["FR009"]
        }


def test_transaction_and_balances_unchanged(
    db_session,
    service,
    banking_data
):

    service.assess(
        user_id=banking_data["user_id"],
        transaction_id=banking_data["transaction_id"]
    )

    with db_session.begin():

        transaction = db_session.get(
            Transaction,
            banking_data["transaction_id"],
            populate_existing=True
        )

        source = db_session.get(
            Account,
            banking_data["source_id"],
            populate_existing=True
        )

        destination = db_session.get(
            Account,
            banking_data["destination_id"],
            populate_existing=True
        )

        assert transaction.status == (
            TransactionStatus.PENDING.value
        )

        assert source.balance == Decimal("200000.00")

        assert destination.balance == Decimal("50000.00")


# --------------------------------------------------
# Idempotency and duplicate prevention
# --------------------------------------------------

def test_existing_assessment_reused(
    service,
    banking_data
):

    parameters = {
        "user_id": banking_data["user_id"],
        "transaction_id": banking_data["transaction_id"]
    }

    first = service.assess(**parameters)

    second = service.assess(**parameters)

    assert first.created is True

    assert second.created is False

    assert first.assessment == second.assessment

    assert first.decision == second.decision


def test_duplicate_audit_prevented(
    db_session,
    service,
    banking_data
):

    for _ in range(3):

        service.assess(
            user_id=banking_data["user_id"],
            transaction_id=banking_data["transaction_id"]
        )

    assert count_records(
        db_session,
        banking_data["transaction_id"]
    ) == (1, 1)


def test_existing_assessment_not_recalculated(
    service,
    banking_data,
    monkeypatch
):

    parameters = {
        "user_id": banking_data["user_id"],
        "transaction_id": banking_data["transaction_id"]
    }

    first = service.assess(**parameters)

    def unexpected_evaluation(*args, **kwargs):

        pytest.fail(
            "Existing assessment must not be recalculated."
        )

    monkeypatch.setattr(
        service.engine,
        "evaluate",
        unexpected_evaluation
    )

    second = service.assess(**parameters)

    assert second.created is False

    assert first.assessment.id == second.assessment.id


def test_multiple_assessments_rejected(
    db_session,
    service,
    banking_data
):

    parameters = {
        "user_id": banking_data["user_id"],
        "transaction_id": banking_data["transaction_id"]
    }

    service.assess(**parameters)

    with db_session.begin():

        context = service.context_builder.build(
            **parameters
        )

        result = service.engine.evaluate(context)

        service.assessments.create(
            transaction_id=parameters["transaction_id"],
            result=result
        )

    with pytest.raises(
        ConflictException,
        match="Multiple fraud assessments"
    ):

        service.assess(**parameters)

    assert count_records(
        db_session,
        parameters["transaction_id"]
    ) == (2, 1)


def test_existing_policy_version_mismatch(
    db_session,
    service,
    banking_data
):

    parameters = {
        "user_id": banking_data["user_id"],
        "transaction_id": banking_data["transaction_id"]
    }

    service.assess(**parameters)

    config = replace(
        DEFAULT_RISK_CONFIG,
        rule_version="2.0.0"
    )

    new_service = FraudAssessmentService(
        db_session,
        config
    )

    with pytest.raises(
        InvalidRiskAssessmentError,
        match="version does not match"
    ):

        new_service.assess(**parameters)

    assert count_records(
        db_session,
        parameters["transaction_id"]
    ) == (1, 1)


# --------------------------------------------------
# Authorization and transaction eligibility
# --------------------------------------------------

def test_unknown_transaction(
    service,
    banking_data
):

    with pytest.raises(NotFoundException):

        service.assess(
            user_id=banking_data["user_id"],
            transaction_id=uuid4()
        )


def test_foreign_transaction_rejected(
    db_session,
    service,
    banking_data
):

    with pytest.raises(NotFoundException):

        service.assess(
            user_id=banking_data["recipient_id"],
            transaction_id=banking_data["transaction_id"]
        )

    assert count_records(
        db_session,
        banking_data["transaction_id"]
    ) == (0, 0)


def test_unknown_customer(
    service,
    banking_data
):

    with pytest.raises(UnauthorizedException):

        service.assess(
            user_id=uuid4(),
            transaction_id=banking_data["transaction_id"]
        )


def test_inactive_customer(
    service,
    banking_factory
):

    data = banking_factory(
        is_active=False
    )

    with pytest.raises(UnauthorizedException):

        service.assess(
            user_id=data["user_id"],
            transaction_id=data["transaction_id"]
        )


@pytest.mark.parametrize(
    "role",
    [UserRole.ADMIN, UserRole.REVIEWER]
)
def test_non_customer_rejected(
    service,
    banking_factory,
    role
):

    data = banking_factory(
        role=role
    )

    with pytest.raises(ForbiddenException):

        service.assess(
            user_id=data["user_id"],
            transaction_id=data["transaction_id"]
        )


@pytest.mark.parametrize(
    "status",
    [
        TransactionStatus.PENDING_REVIEW,
        TransactionStatus.APPROVED,
        TransactionStatus.REJECTED,
        TransactionStatus.COMPLETED,
        TransactionStatus.FAILED
    ]
)
def test_ineligible_transaction_status(
    db_session,
    service,
    banking_factory,
    status
):

    data = banking_factory(
        status=status
    )

    with pytest.raises(ConflictException):

        service.assess(
            user_id=data["user_id"],
            transaction_id=data["transaction_id"]
        )

    assert count_records(
        db_session,
        data["transaction_id"]
    ) == (0, 0)


# --------------------------------------------------
# Atomic rollback protection
# --------------------------------------------------

@pytest.mark.parametrize(
    "component, method",
    [
        ("context_builder", "build"),
        ("engine", "evaluate"),
        ("policy", "decide"),
        ("assessments", "create")
    ]
)
def test_component_failure_rolls_back(
    db_session,
    service,
    banking_data,
    monkeypatch,
    component,
    method
):

    def fail(*args, **kwargs):

        raise RuntimeError(
            "Simulated component failure."
        )

    monkeypatch.setattr(
        getattr(service, component),
        method,
        fail
    )

    with pytest.raises(
        RuntimeError,
        match="Simulated component failure"
    ):

        service.assess(
            user_id=banking_data["user_id"],
            transaction_id=banking_data["transaction_id"]
        )

    assert count_records(
        db_session,
        banking_data["transaction_id"]
    ) == (0, 0)


def test_audit_failure_rolls_back_assessment(
    db_session,
    service,
    banking_data,
    monkeypatch
):

    original = service._record_audit

    def fail_after_audit(**kwargs):

        original(**kwargs)

        raise RuntimeError(
            "Simulated audit failure."
        )

    monkeypatch.setattr(
        service,
        "_record_audit",
        fail_after_audit
    )

    with pytest.raises(
        RuntimeError,
        match="Simulated audit failure"
    ):

        service.assess(
            user_id=banking_data["user_id"],
            transaction_id=banking_data["transaction_id"]
        )

    assert count_records(
        db_session,
        banking_data["transaction_id"]
    ) == (0, 0)


def test_retry_after_rollback(
    db_session,
    service,
    banking_data,
    monkeypatch
):

    parameters = {
        "user_id": banking_data["user_id"],
        "transaction_id": banking_data["transaction_id"]
    }

    def fail(**kwargs):

        raise RuntimeError("Simulated audit failure.")

    with monkeypatch.context() as patch:

        patch.setattr(
            service,
            "_record_audit",
            fail
        )

        with pytest.raises(RuntimeError):

            service.assess(**parameters)

    outcome = service.assess(**parameters)

    assert outcome.created is True

    assert count_records(
        db_session,
        parameters["transaction_id"]
    ) == (1, 1)


# --------------------------------------------------
# Transaction boundary verification
# --------------------------------------------------

def test_active_transaction_required(
    service,
    banking_data
):

    with pytest.raises(
        RuntimeError,
        match="active database transaction"
    ):

        service.assess_in_transaction(
            user_id=banking_data["user_id"],
            transaction_id=banking_data["transaction_id"]
        )


def test_standalone_requires_clean_session(
    db_session,
    service,
    banking_data
):

    with db_session.begin():

        with pytest.raises(
            RuntimeError,
            match="clean database session"
        ):

            service.assess(
                user_id=banking_data["user_id"],
                transaction_id=banking_data["transaction_id"]
            )


def test_caller_controlled_commit(
    db_session,
    service,
    banking_data
):

    with db_session.begin():

        outcome = service.assess_in_transaction(
            user_id=banking_data["user_id"],
            transaction_id=banking_data["transaction_id"]
        )

        assert outcome.created is True

        assert db_session.in_transaction()

    assert count_records(
        db_session,
        banking_data["transaction_id"]
    ) == (1, 1)


def test_caller_controlled_rollback(
    db_session,
    service,
    banking_data
):

    with pytest.raises(
        RuntimeError,
        match="Workflow failure"
    ):

        with db_session.begin():

            service.assess_in_transaction(
                user_id=banking_data["user_id"],
                transaction_id=banking_data["transaction_id"]
            )

            raise RuntimeError("Workflow failure.")

    assert count_records(
        db_session,
        banking_data["transaction_id"]
    ) == (0, 0)


# --------------------------------------------------
# Custom risk policy
# --------------------------------------------------

def test_custom_policy_configuration(
    db_session,
    banking_data
):

    config = replace(
        DEFAULT_RISK_CONFIG,
        rule_version="1.1.0",
        first_time_recipient_points=35
    )

    service = FraudAssessmentService(
        db_session,
        config
    )

    outcome = service.assess(
        user_id=banking_data["user_id"],
        transaction_id=banking_data["transaction_id"]
    )

    assert outcome.assessment.risk_score == 35

    assert outcome.assessment.rule_version == "1.1.0"

    assert outcome.decision.decision == (
        RiskDecision.REQUIRE_HUMAN_REVIEW
    )

@pytest.mark.parametrize(
    "config",
    [None, {}, "invalid", 100]
)
def test_invalid_service_configuration(
    db_session,
    config
):

    with pytest.raises(TypeError):

        FraudAssessmentService(
            db_session,
            config
        )