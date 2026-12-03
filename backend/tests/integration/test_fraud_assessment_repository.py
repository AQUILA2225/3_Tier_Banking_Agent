from datetime import timedelta, timezone
from decimal import Decimal
from uuid import uuid4

import pytest

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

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
    RiskLevel
)

from app.repositories.fraud_assessment_repository import (
    FraudAssessmentRepository
)

from app.schemas.fraud import (
    RiskFactor,
    RiskAssessmentResult,
    FraudAssessmentResponse
)


pytestmark = pytest.mark.integration


# --------------------------------------------------
# Repository fixture
# --------------------------------------------------

@pytest.fixture
def repository(db_session):

    return FraudAssessmentRepository(db_session)


# --------------------------------------------------
# Real banking transaction fixture
# --------------------------------------------------

@pytest.fixture
def transaction_factory(db_session):

    def create_user():

        user = User(
            full_name="Fraud Integration Customer",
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

    prefix = str(
        uuid4().int % (10 ** 17)
    ).zfill(17)

    source = Account(
        user_id=customer.id,
        account_number=f"{prefix}001",
        account_type=AccountType.SAVINGS.value,
        balance=Decimal("200000.00"),
        currency="INR",
        status=AccountStatus.ACTIVE.value
    )

    destination = Account(
        user_id=recipient.id,
        account_number=f"{prefix}002",
        account_type=AccountType.SAVINGS.value,
        balance=Decimal("50000.00"),
        currency="INR",
        status=AccountStatus.ACTIVE.value
    )

    db_session.add_all([
        source,
        destination
    ])

    db_session.flush()

    beneficiary = Beneficiary(
        user_id=customer.id,
        account_id=destination.id,
        nickname="Fraud test recipient",
        is_active=True
    )

    db_session.add(beneficiary)
    db_session.flush()

    def factory():

        transaction = Transaction(
            initiated_by=customer.id,
            source_account_id=source.id,
            destination_account_id=destination.id,
            beneficiary_id=beneficiary.id,
            amount=Decimal("50000.00"),
            currency="INR",
            status=TransactionStatus.PENDING.value,
            idempotency_key=uuid4(),
            description="Fraud assessment test"
        )

        db_session.add(transaction)
        db_session.flush()

        return transaction

    return factory


@pytest.fixture
def transaction(transaction_factory):

    return transaction_factory()


# --------------------------------------------------
# Valid risk assessment fixture
# --------------------------------------------------

@pytest.fixture
def risk_result():

    return RiskAssessmentResult(
        risk_score=40,
        risk_level=RiskLevel.MEDIUM,
        risk_factors=[
            RiskFactor(
                rule_id="FR001",
                name="HIGH_TRANSACTION_AMOUNT",
                points=25,
                reason="Transaction amount exceeds threshold."
            ),
            RiskFactor(
                rule_id="FR004",
                name="NEW_BENEFICIARY",
                points=15,
                reason="Beneficiary was recently created."
            )
        ],
        rule_version="1.0.0"
    )


@pytest.fixture
def assessment(
    repository,
    transaction,
    risk_result
):

    return repository.create(
        transaction_id=transaction.id,
        result=risk_result
    )


# --------------------------------------------------
# Assessment creation
# --------------------------------------------------

def test_create_assessment(
    assessment,
    transaction
):

    assert assessment.id is not None

    assert assessment.transaction_id == transaction.id

    assert assessment.risk_score == 40

    assert assessment.risk_level == RiskLevel.MEDIUM.value

    assert assessment.rule_version == "1.0.0"

    assert assessment.created_at is not None


def test_assessment_persisted(
    db_session,
    assessment
):

    assessment_id = assessment.id

    db_session.expire_all()

    persisted = db_session.scalar(
        select(FraudAssessment).where(
            FraudAssessment.id == assessment_id
        )
    )

    assert persisted is not None

    assert persisted.risk_score == 40


def test_jsonb_risk_factor_storage(
    db_session,
    assessment
):

    assessment_id = assessment.id

    db_session.expire_all()

    persisted = db_session.get(
        FraudAssessment,
        assessment_id
    )

    assert isinstance(
        persisted.risk_factors,
        list
    )

    assert len(persisted.risk_factors) == 2

    assert persisted.risk_factors[0] == {
        "rule_id": "FR001",
        "name": "HIGH_TRANSACTION_AMOUNT",
        "points": 25,
        "reason": "Transaction amount exceeds threshold."
    }

    assert persisted.risk_factors[1]["rule_id"] == "FR004"


def test_create_zero_risk_assessment(
    repository,
    transaction
):

    result = RiskAssessmentResult(
        risk_score=0,
        risk_level=RiskLevel.LOW,
        risk_factors=[],
        rule_version="1.0.0"
    )

    assessment = repository.create(
        transaction_id=transaction.id,
        result=result
    )

    assert assessment.risk_score == 0

    assert assessment.risk_level == "LOW"

    assert assessment.risk_factors == []


def test_create_high_risk_assessment(
    repository,
    transaction
):

    result = RiskAssessmentResult(
        risk_score=85,
        risk_level=RiskLevel.HIGH,
        risk_factors=[
            RiskFactor(
                rule_id="FR002",
                name="VERY_HIGH_TRANSACTION_AMOUNT",
                points=40,
                reason="Very high transaction amount."
            ),
            RiskFactor(
                rule_id="FR003",
                name="HIGH_BALANCE_UTILIZATION",
                points=20,
                reason="High balance utilization."
            ),
            RiskFactor(
                rule_id="FR005",
                name="HIGH_TRANSACTION_VELOCITY",
                points=25,
                reason="High transaction velocity."
            )
        ],
        rule_version="1.0.0"
    )

    assessment = repository.create(
        transaction_id=transaction.id,
        result=result
    )

    assert assessment.risk_score == 85

    assert assessment.risk_level == "HIGH"

    assert len(assessment.risk_factors) == 3


def test_create_preserves_transaction_status(
    assessment,
    transaction,
    db_session
):

    db_session.refresh(transaction)

    assert transaction.status == (
        TransactionStatus.PENDING.value
    )


def test_create_preserves_account_balances(
    assessment,
    transaction,
    db_session
):

    source = db_session.get(
        Account,
        transaction.source_account_id,
        populate_existing=True
    )

    destination = db_session.get(
        Account,
        transaction.destination_account_id,
        populate_existing=True
    )

    assert source.balance == Decimal("200000.00")

    assert destination.balance == Decimal("50000.00")


# --------------------------------------------------
# Assessment retrieval
# --------------------------------------------------

@pytest.mark.parametrize(
    "for_update",
    [False, True]
)
def test_get_by_id(
    repository,
    assessment,
    for_update
):

    result = repository.get_by_id(
        assessment.id,
        for_update=for_update
    )

    assert result is not None

    assert result.id == assessment.id


def test_get_missing_assessment(repository):

    assert repository.get_by_id(uuid4()) is None


@pytest.mark.parametrize(
    "for_update",
    [False, True]
)
def test_get_by_transaction_id(
    repository,
    transaction,
    assessment,
    for_update
):

    result = repository.get_by_transaction_id(
        transaction.id,
        for_update=for_update
    )

    assert result is not None

    assert result.id == assessment.id


def test_transaction_without_assessment(
    repository,
    transaction
):

    assert repository.get_by_transaction_id(
        transaction.id
    ) is None


def test_unknown_transaction(repository):

    assert repository.get_by_transaction_id(
        uuid4()
    ) is None


# --------------------------------------------------
# Historical assessments
# --------------------------------------------------

def test_multiple_assessments_preserved(
    repository,
    transaction,
    assessment,
    risk_result
):

    second = repository.create(
        transaction_id=transaction.id,
        result=risk_result
    )

    assert second.id != assessment.id

    assert repository.count_by_transaction_id(
        transaction.id
    ) == 2


def test_latest_assessment_ordering(
    repository,
    transaction,
    assessment,
    risk_result,
    db_session
):

    second = repository.create(
        transaction_id=transaction.id,
        result=risk_result
    )

    # Explicit timestamps ensure deterministic ordering.
    second.created_at = (
        assessment.created_at
        + timedelta(seconds=1)
    )

    db_session.flush()

    latest = repository.get_by_transaction_id(
        transaction.id
    )

    assert latest.id == second.id


def test_equal_timestamp_ordering(
    repository,
    transaction,
    assessment,
    risk_result,
    db_session
):

    second = repository.create(
        transaction_id=transaction.id,
        result=risk_result
    )

    second.created_at = assessment.created_at

    db_session.flush()

    latest = repository.get_by_transaction_id(
        transaction.id
    )

    assert latest.id == max(
        assessment.id,
        second.id
    )


def test_rule_version_history(
    repository,
    transaction,
    assessment,
    risk_result
):

    data = risk_result.model_dump()

    data["rule_version"] = "1.1.0"

    updated_result = RiskAssessmentResult.model_validate(
        data
    )

    repository.create(
        transaction_id=transaction.id,
        result=updated_result
    )

    results = repository.list_by_transaction_id(
        transaction.id
    )

    assert {
        result.rule_version
        for result in results
    } == {
        "1.0.0",
        "1.1.0"
    }


# --------------------------------------------------
# Pagination and transaction isolation
# --------------------------------------------------

def test_list_empty_assessments(
    repository,
    transaction
):

    assert repository.list_by_transaction_id(
        transaction.id
    ) == []


def test_list_assessments(
    repository,
    transaction,
    risk_result
):

    created = [
        repository.create(
            transaction_id=transaction.id,
            result=risk_result
        )
        for _ in range(3)
    ]

    results = repository.list_by_transaction_id(
        transaction.id
    )

    assert len(results) == 3

    assert {
        result.id
        for result in results
    } == {
        item.id
        for item in created
    }


def test_assessment_pagination(
    repository,
    transaction,
    risk_result
):

    for _ in range(5):

        repository.create(
            transaction_id=transaction.id,
            result=risk_result
        )

    first = repository.list_by_transaction_id(
        transaction.id,
        limit=2,
        offset=0
    )

    second = repository.list_by_transaction_id(
        transaction.id,
        limit=2,
        offset=2
    )

    third = repository.list_by_transaction_id(
        transaction.id,
        limit=2,
        offset=4
    )

    assert len(first) == 2
    assert len(second) == 2
    assert len(third) == 1

    ids = [
        item.id
        for item in first + second + third
    ]

    assert len(set(ids)) == 5


def test_offset_beyond_assessments(
    repository,
    transaction,
    assessment
):

    assert repository.list_by_transaction_id(
        transaction.id,
        offset=100
    ) == []


@pytest.mark.parametrize(
    "limit",
    [0, -1, 101, True, 1.5, "20"]
)
def test_invalid_limit(
    repository,
    transaction,
    limit
):

    with pytest.raises(ValueError):

        repository.list_by_transaction_id(
            transaction.id,
            limit=limit
        )


@pytest.mark.parametrize(
    "offset",
    [-1, 2147483648, True, 1.5, "0"]
)
def test_invalid_offset(
    repository,
    transaction,
    offset
):

    with pytest.raises(ValueError):

        repository.list_by_transaction_id(
            transaction.id,
            offset=offset
        )


def test_assessments_scoped_to_transaction(
    repository,
    transaction,
    transaction_factory,
    assessment,
    risk_result
):

    other_transaction = transaction_factory()

    other_assessment = repository.create(
        transaction_id=other_transaction.id,
        result=risk_result
    )

    results = repository.list_by_transaction_id(
        transaction.id
    )

    assert len(results) == 1

    assert results[0].id == assessment.id

    assert results[0].id != other_assessment.id

    assert repository.count_by_transaction_id(
        other_transaction.id
    ) == 1


def test_count_empty_assessments(
    repository,
    transaction
):

    assert repository.count_by_transaction_id(
        transaction.id
    ) == 0


def test_count_existing_assessments(
    repository,
    transaction,
    assessment
):

    assert repository.count_by_transaction_id(
        transaction.id
    ) == 1


# --------------------------------------------------
# Database integrity and rollback
# --------------------------------------------------

def test_invalid_transaction_foreign_key(
    repository,
    db_session,
    risk_result
):

    with pytest.raises(IntegrityError):

        with db_session.begin_nested():

            repository.create(
                transaction_id=uuid4(),
                result=risk_result
            )


def test_assessment_rollback(
    repository,
    transaction,
    risk_result,
    db_session
):

    transaction_id = transaction.id

    with pytest.raises(
        RuntimeError,
        match="Simulated assessment failure"
    ):

        with db_session.begin_nested():

            repository.create(
                transaction_id=transaction_id,
                result=risk_result
            )

            assert repository.count_by_transaction_id(
                transaction_id
            ) == 1

            raise RuntimeError(
                "Simulated assessment failure"
            )

    assert repository.count_by_transaction_id(
        transaction_id
    ) == 0


# --------------------------------------------------
# Schema compatibility
# --------------------------------------------------

def test_database_response_serialization(
    repository,
    assessment
):

    persisted = repository.get_by_id(
        assessment.id
    )

    assert persisted.created_at.utcoffset() is not None

    response = FraudAssessmentResponse.model_validate({
        "id": persisted.id,
        "transaction_id": persisted.transaction_id,
        "risk_score": persisted.risk_score,
        "risk_level": persisted.risk_level,
        "risk_factors": persisted.risk_factors,
        "rule_version": persisted.rule_version,
        "created_at": persisted.created_at.astimezone(
            timezone.utc
        )
    })

    data = response.model_dump(mode="json")

    assert data["id"] == str(assessment.id)

    assert data["risk_score"] == 40

    assert data["risk_level"] == "MEDIUM"

    assert len(data["risk_factors"]) == 2

    assert data["rule_version"] == "1.0.0"