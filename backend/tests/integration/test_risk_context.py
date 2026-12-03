from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import uuid4

import pytest

from app.core.exceptions import (
    BadRequestException,
    NotFoundException
)

from app.fraud.risk_config import DEFAULT_RISK_CONFIG
from app.fraud.risk_context import RiskContextBuilder

from app.models import (
    User,
    UserRole,
    Account,
    AccountType,
    AccountStatus,
    Beneficiary,
    Transaction,
    TransactionStatus
)


pytestmark = pytest.mark.integration

NOW = datetime(
    2026, 12, 3, 12, 0,
    tzinfo=timezone.utc
)


# --------------------------------------------------
# Banking data fixture
# --------------------------------------------------

@pytest.fixture
def banking_data(db_session):

    def create_user():

        user = User(
            full_name="Risk Context Customer",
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
    other_customer = create_user()

    def create_account(user):

        account = Account(
            user_id=user.id,
            account_number=str(
                uuid4().int % (10 ** 20)
            ).zfill(20),
            account_type=AccountType.SAVINGS.value,
            balance=Decimal("200000.00"),
            currency="INR",
            status=AccountStatus.ACTIVE.value
        )

        db_session.add(account)
        db_session.flush()

        return account

    source = create_account(customer)
    destination = create_account(recipient)
    other_source = create_account(other_customer)

    def create_beneficiary(user, account):

        beneficiary = Beneficiary(
            user_id=user.id,
            account_id=account.id,
            nickname="Risk context recipient",
            is_active=True,
            created_at=NOW - timedelta(days=2)
        )

        db_session.add(beneficiary)
        db_session.flush()

        return beneficiary

    beneficiary = create_beneficiary(
        customer,
        destination
    )

    other_beneficiary = create_beneficiary(
        other_customer,
        destination
    )

    alternate_beneficiary = create_beneficiary(
        customer,
        other_source
    )

    return {
        "customer": customer,
        "other_customer": other_customer,
        "source": source,
        "destination": destination,
        "other_source": other_source,
        "beneficiary": beneficiary,
        "other_beneficiary": other_beneficiary,
        "alternate_beneficiary": alternate_beneficiary
    }


# --------------------------------------------------
# Transaction factory
# --------------------------------------------------

@pytest.fixture
def transaction_factory(
    db_session,
    banking_data
):

    def factory(
        *,
        amount="10000.00",
        status=TransactionStatus.PENDING,
        created_at=NOW - timedelta(minutes=5),
        updated_at=None,
        completed_at=None,
        other_customer=False,
        alternate_recipient=False
    ):

        data = banking_data

        if other_customer:

            user = data["other_customer"]
            source = data["other_source"]
            beneficiary = data["other_beneficiary"]

        else:

            user = data["customer"]
            source = data["source"]

            beneficiary = (
                data["alternate_beneficiary"]
                if alternate_recipient
                else data["beneficiary"]
            )

        if updated_at is None:

            updated_at = (
                completed_at
                if completed_at is not None
                else created_at
            )

        if status == TransactionStatus.COMPLETED:

            if completed_at is None:

                completed_at = updated_at

        transaction = Transaction(
            initiated_by=user.id,
            source_account_id=source.id,
            destination_account_id=beneficiary.account_id,
            beneficiary_id=beneficiary.id,
            amount=Decimal(amount),
            currency="INR",
            status=status.value,
            idempotency_key=uuid4(),
            description="Risk context integration test",
            failure_code=(
                "VALIDATION_FAILED"
                if status == TransactionStatus.FAILED
                else None
            ),
            created_at=created_at,
            updated_at=updated_at,
            completed_at=completed_at
        )

        db_session.add(transaction)
        db_session.flush()

        return transaction

    return factory


@pytest.fixture
def current_transaction(transaction_factory):

    return transaction_factory(
        amount="50000.00",
        created_at=NOW
    )


@pytest.fixture
def build_context(
    db_session,
    current_transaction
):

    def build(
        config=DEFAULT_RISK_CONFIG,
        **changes
    ):

        parameters = {
            "user_id": current_transaction.initiated_by,
            "transaction_id": current_transaction.id,
            "evaluated_at": NOW
        }

        parameters.update(changes)

        return RiskContextBuilder(
            db_session,
            config
        ).build(**parameters)

    return build


# --------------------------------------------------
# Basic context construction
# --------------------------------------------------

def test_valid_risk_context(
    build_context,
    current_transaction
):

    context = build_context()

    assert context.transaction_id == current_transaction.id

    assert context.user_id == current_transaction.initiated_by

    assert context.amount == Decimal("50000.00")

    assert context.source_balance == Decimal("200000.00")

    assert context.evaluated_at == NOW

    assert context.beneficiary_created_at == (
        NOW - timedelta(days=2)
    )


def test_empty_transaction_history(build_context):

    context = build_context()

    assert context.recent_attempt_count == 0
    assert context.daily_attempt_count == 0
    assert context.failed_attempt_count == 0
    assert context.historical_completed_count == 0
    assert context.historical_average_amount is None
    assert context.has_previous_completed_transfer is False


def test_current_transaction_excluded(
    build_context,
    current_transaction
):

    context = build_context()

    assert context.transaction_id == current_transaction.id
    assert context.recent_attempt_count == 0
    assert context.daily_attempt_count == 0


def test_missing_transaction(build_context):

    with pytest.raises(NotFoundException):

        build_context(
            transaction_id=uuid4()
        )


def test_foreign_transaction(
    build_context,
    banking_data
):

    with pytest.raises(NotFoundException):

        build_context(
            user_id=banking_data["other_customer"].id
        )


# --------------------------------------------------
# Velocity boundaries
# --------------------------------------------------

@pytest.mark.parametrize(
    "age, expected",
    [
        (timedelta(minutes=9), 1),
        (timedelta(minutes=10), 1),
        (
            timedelta(minutes=10)
            + timedelta(microseconds=1),
            0
        )
    ]
)
def test_velocity_window(
    transaction_factory,
    build_context,
    age,
    expected
):

    transaction_factory(
        created_at=NOW - age
    )

    context = build_context()

    assert context.recent_attempt_count == expected


@pytest.mark.parametrize(
    "age, expected",
    [
        (timedelta(hours=23), 1),
        (timedelta(hours=24), 1),
        (
            timedelta(hours=24)
            + timedelta(microseconds=1),
            0
        )
    ]
)
def test_daily_window(
    transaction_factory,
    build_context,
    age,
    expected
):

    transaction_factory(
        created_at=NOW - age
    )

    context = build_context()

    assert context.daily_attempt_count == expected


@pytest.mark.parametrize(
    "status",
    list(TransactionStatus)
)
def test_all_statuses_count_as_attempts(
    transaction_factory,
    build_context,
    status
):

    transaction_factory(
        status=status
    )

    context = build_context()

    assert context.recent_attempt_count == 1
    assert context.daily_attempt_count == 1


def test_multiple_attempts(
    transaction_factory,
    build_context
):

    for _ in range(4):

        transaction_factory()

    context = build_context()

    assert context.recent_attempt_count == 4
    assert context.daily_attempt_count == 4


def test_other_customer_history_excluded(
    transaction_factory,
    build_context
):

    transaction_factory(
        other_customer=True,
        status=TransactionStatus.COMPLETED
    )

    context = build_context()

    assert context.recent_attempt_count == 0
    assert context.daily_attempt_count == 0
    assert context.historical_completed_count == 0
    assert context.has_previous_completed_transfer is False


def test_future_transaction_excluded(
    transaction_factory,
    build_context
):

    transaction_factory(
        created_at=NOW + timedelta(seconds=1)
    )

    context = build_context()

    assert context.recent_attempt_count == 0
    assert context.daily_attempt_count == 0


# --------------------------------------------------
# Failed transaction analysis
# --------------------------------------------------

@pytest.mark.parametrize(
    "age, expected",
    [
        (timedelta(hours=23), 1),
        (timedelta(hours=24), 1),
        (
            timedelta(hours=24)
            + timedelta(microseconds=1),
            0
        )
    ]
)
def test_failed_transfer_window(
    transaction_factory,
    build_context,
    age,
    expected
):

    transaction_factory(
        status=TransactionStatus.FAILED,
        created_at=NOW - timedelta(days=3),
        updated_at=NOW - age
    )

    context = build_context()

    assert context.failed_attempt_count == expected


def test_rejected_not_counted_as_failed(
    transaction_factory,
    build_context
):

    transaction_factory(
        status=TransactionStatus.REJECTED
    )

    context = build_context()

    assert context.failed_attempt_count == 0


def test_future_failure_excluded(
    transaction_factory,
    build_context
):

    transaction_factory(
        status=TransactionStatus.FAILED,
        updated_at=NOW + timedelta(seconds=1)
    )

    context = build_context()

    assert context.failed_attempt_count == 0


# --------------------------------------------------
# Historical completed transactions
# --------------------------------------------------

def test_historical_average(
    transaction_factory,
    build_context
):

    for amount in [
        "10000.00",
        "20000.00",
        "30000.00"
    ]:

        transaction_factory(
            amount=amount,
            status=TransactionStatus.COMPLETED
        )

    context = build_context()

    assert context.historical_completed_count == 3

    assert context.historical_average_amount == Decimal(
        "20000.00"
    )


def test_fractional_historical_average(
    transaction_factory,
    build_context
):

    for amount in ["10.00", "10.00", "10.01"]:

        transaction_factory(
            amount=amount,
            status=TransactionStatus.COMPLETED
        )

    context = build_context()

    assert context.historical_completed_count == 3

    assert (
        Decimal("10.0033")
        < context.historical_average_amount
        < Decimal("10.0034")
    )


@pytest.mark.parametrize(
    "age, expected",
    [
        (timedelta(days=29), 1),
        (timedelta(days=30), 1),
        (
            timedelta(days=30)
            + timedelta(microseconds=1),
            0
        )
    ]
)
def test_historical_window(
    transaction_factory,
    build_context,
    age,
    expected
):

    transaction_factory(
        status=TransactionStatus.COMPLETED,
        created_at=NOW - timedelta(days=31),
        completed_at=NOW - age
    )

    context = build_context()

    assert context.historical_completed_count == expected


def test_pending_excluded_from_average(
    transaction_factory,
    build_context
):

    transaction_factory(
        amount="100000.00",
        status=TransactionStatus.PENDING
    )

    transaction_factory(
        amount="10000.00",
        status=TransactionStatus.COMPLETED
    )

    context = build_context()

    assert context.historical_completed_count == 1

    assert context.historical_average_amount == Decimal(
        "10000.00"
    )


def test_future_completion_excluded(
    transaction_factory,
    build_context
):

    transaction_factory(
        status=TransactionStatus.COMPLETED,
        completed_at=NOW + timedelta(seconds=1)
    )

    context = build_context()

    assert context.historical_completed_count == 0
    assert context.has_previous_completed_transfer is False


# --------------------------------------------------
# Previous recipient analysis
# --------------------------------------------------

def test_previous_completed_recipient(
    transaction_factory,
    build_context
):

    transaction_factory(
        status=TransactionStatus.COMPLETED
    )

    context = build_context()

    assert context.has_previous_completed_transfer is True


def test_old_recipient_history_preserved(
    transaction_factory,
    build_context
):

    transaction_factory(
        status=TransactionStatus.COMPLETED,
        created_at=NOW - timedelta(days=90)
    )

    context = build_context()

    assert context.historical_completed_count == 0
    assert context.has_previous_completed_transfer is True


def test_other_recipient_not_counted(
    transaction_factory,
    build_context
):

    transaction_factory(
        status=TransactionStatus.COMPLETED,
        alternate_recipient=True
    )

    context = build_context()

    assert context.historical_completed_count == 1
    assert context.has_previous_completed_transfer is False


def test_pending_recipient_not_counted(
    transaction_factory,
    build_context
):

    transaction_factory(
        status=TransactionStatus.PENDING
    )

    context = build_context()

    assert context.has_previous_completed_transfer is False


# --------------------------------------------------
# Custom policy windows
# --------------------------------------------------

def test_custom_velocity_window(
    transaction_factory,
    build_context
):

    transaction_factory(
        created_at=NOW - timedelta(minutes=15)
    )

    config = replace(
        DEFAULT_RISK_CONFIG,
        rule_version="1.1.0",
        velocity_window_minutes=20
    )

    assert build_context().recent_attempt_count == 0

    assert build_context(
        config=config
    ).recent_attempt_count == 1


def test_custom_daily_window(
    transaction_factory,
    build_context
):

    transaction_factory(
        created_at=NOW - timedelta(hours=30)
    )

    config = replace(
        DEFAULT_RISK_CONFIG,
        rule_version="1.1.0",
        daily_window_hours=48
    )

    assert build_context().daily_attempt_count == 0

    assert build_context(
        config=config
    ).daily_attempt_count == 1


def test_custom_history_window(
    transaction_factory,
    build_context
):

    transaction_factory(
        status=TransactionStatus.COMPLETED,
        created_at=NOW - timedelta(days=40)
    )

    config = replace(
        DEFAULT_RISK_CONFIG,
        rule_version="1.1.0",
        history_window_days=60
    )

    assert build_context().historical_completed_count == 0

    assert build_context(
        config=config
    ).historical_completed_count == 1


def test_custom_failed_window(
    transaction_factory,
    build_context
):

    transaction_factory(
        status=TransactionStatus.FAILED,
        created_at=NOW - timedelta(hours=30)
    )

    config = replace(
        DEFAULT_RISK_CONFIG,
        rule_version="1.1.0",
        failed_transfer_window_hours=48
    )

    assert build_context().failed_attempt_count == 0

    assert build_context(
        config=config
    ).failed_attempt_count == 1


# --------------------------------------------------
# Timestamp and transaction safety
# --------------------------------------------------

def test_timezone_normalization(build_context):

    local_time = NOW.astimezone(
        timezone(timedelta(hours=5, minutes=30))
    )

    context = build_context(
        evaluated_at=local_time
    )

    assert context.evaluated_at == NOW

    assert context.evaluated_at.utcoffset() == timedelta(0)


def test_naive_timestamp_rejected(build_context):

    with pytest.raises(ValueError):

        build_context(
            evaluated_at=NOW.replace(tzinfo=None)
        )


def test_future_current_transaction_rejected(
    build_context
):

    with pytest.raises(BadRequestException):

        build_context(
            evaluated_at=NOW - timedelta(seconds=1)
        )


def test_active_transaction_required(db_session):

    db_session.rollback()

    builder = RiskContextBuilder(db_session)

    with pytest.raises(
        RuntimeError,
        match="active database transaction"
    ):

        builder.build(
            user_id=uuid4(),
            transaction_id=uuid4(),
            evaluated_at=NOW
        )


def test_context_builder_preserves_state(
    db_session,
    build_context,
    current_transaction,
    banking_data
):

    build_context()

    db_session.refresh(current_transaction)

    db_session.refresh(
        banking_data["source"]
    )

    db_session.refresh(
        banking_data["destination"]
    )

    assert current_transaction.status == (
        TransactionStatus.PENDING.value
    )

    assert banking_data["source"].balance == Decimal(
        "200000.00"
    )

    assert banking_data["destination"].balance == Decimal(
        "200000.00"
    )