from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy.exc import IntegrityError

from app.core.exceptions import ConflictException
from app.models import (
    Account,
    AccountStatus,
    AccountType,
    Beneficiary,
    Transaction,
    TransactionStatus,
    TransferConfirmation,
    User,
    UserRole,
)
from app.repositories.transfer_confirmation_repository import (
    TransferConfirmationRepository,
)
from app.schemas.confirmation import TransferSnapshot


pytestmark = pytest.mark.integration


NOW = datetime(
    2026, 1, 1, 12, 0,
    tzinfo=timezone.utc,
)


@pytest.fixture
def repository(db_session):

    return TransferConfirmationRepository(db_session)


@pytest.fixture
def transfer(db_session):

    customer = User(
        full_name="Confirmation Test Customer",
        email=f"{uuid4().hex}@example.com",
        password_hash="test-only-password-hash",
        role=UserRole.CUSTOMER.value,
        is_active=True,
    )

    recipient = User(
        full_name="Confirmation Test Recipient",
        email=f"{uuid4().hex}@example.com",
        password_hash="test-only-password-hash",
        role=UserRole.CUSTOMER.value,
        is_active=True,
    )

    db_session.add_all([customer, recipient])
    db_session.flush()

    source = Account(
        user_id=customer.id,
        account_number=str(uuid4().int)[:20],
        account_type=AccountType.SAVINGS.value,
        balance=Decimal("100000.00"),
        currency="INR",
        status=AccountStatus.ACTIVE.value,
    )

    destination = Account(
        user_id=recipient.id,
        account_number=str(uuid4().int)[:20],
        account_type=AccountType.SAVINGS.value,
        balance=Decimal("10000.00"),
        currency="INR",
        status=AccountStatus.ACTIVE.value,
    )

    db_session.add_all([source, destination])
    db_session.flush()

    beneficiary = Beneficiary(
        user_id=customer.id,
        account_id=destination.id,
        nickname="Test Recipient",
        is_active=True,
    )

    db_session.add(beneficiary)
    db_session.flush()

    transaction = Transaction(
        initiated_by=customer.id,
        source_account_id=source.id,
        destination_account_id=destination.id,
        beneficiary_id=beneficiary.id,
        amount=Decimal("5000.50"),
        currency="INR",
        status=TransactionStatus.PENDING.value,
        idempotency_key=uuid4(),
        description="Rent payment",
    )

    db_session.add(transaction)
    db_session.flush()

    return TransferSnapshot(
        customer_id=customer.id,
        transaction_id=transaction.id,
        source_account_id=source.id,
        destination_account_id=destination.id,
        beneficiary_id=beneficiary.id,
        amount=transaction.amount,
        currency=transaction.currency,
        description=transaction.description,
    )


def create_confirmation(
    repository,
    transfer,
    *,
    issued_at=NOW,
):

    return repository.create(
        transfer=transfer,
        issued_at=issued_at,
        expires_at=issued_at + timedelta(seconds=300),
    )


# --------------------------------------------------
# Creation and retrieval
# --------------------------------------------------


def test_create_confirmation(repository, transfer):

    result = create_confirmation(repository, transfer)

    assert result.id is not None
    assert result.transaction_id == transfer.transaction_id
    assert result.customer_id == transfer.customer_id
    assert result.source_account_id == transfer.source_account_id

    assert (
        result.destination_account_id
        == transfer.destination_account_id
    )

    assert result.beneficiary_id == transfer.beneficiary_id
    assert result.amount == Decimal("5000.50")
    assert result.currency == "INR"
    assert result.description == "Rent payment"
    assert result.confirmed_at is None
    assert result.consumed_at is None


def test_get_owned_confirmation(repository, transfer):

    confirmation = create_confirmation(
        repository,
        transfer,
    )

    result = repository.get_by_id_and_customer_id(
        confirmation.id,
        transfer.customer_id,
    )

    assert result.id == confirmation.id


def test_get_confirmation_with_lock(repository, transfer):

    confirmation = create_confirmation(
        repository,
        transfer,
    )

    result = repository.get_by_id_and_customer_id(
        confirmation.id,
        transfer.customer_id,
        for_update=True,
    )

    assert result.id == confirmation.id


def test_wrong_customer_cannot_retrieve(
    repository,
    transfer,
):

    confirmation = create_confirmation(
        repository,
        transfer,
    )

    result = repository.get_by_id_and_customer_id(
        confirmation.id,
        uuid4(),
    )

    assert result is None


def test_missing_confirmation(repository, transfer):

    assert repository.get_by_id_and_customer_id(
        uuid4(),
        transfer.customer_id,
    ) is None


def test_get_latest_confirmation(repository, transfer):

    first = create_confirmation(
        repository,
        transfer,
    )

    second = create_confirmation(
        repository,
        transfer,
        issued_at=NOW + timedelta(seconds=10),
    )

    result = repository.get_latest(
        transfer.transaction_id,
        transfer.customer_id,
        for_update=True,
    )

    assert result.id == second.id
    assert result.id != first.id


def test_get_latest_wrong_customer(repository, transfer):

    create_confirmation(repository, transfer)

    assert repository.get_latest(
        transfer.transaction_id,
        uuid4(),
    ) is None


def test_get_latest_missing(repository, transfer):

    assert repository.get_latest(
        transfer.transaction_id,
        transfer.customer_id,
    ) is None


# --------------------------------------------------
# Confirmation lifecycle
# --------------------------------------------------


def test_mark_confirmed(repository, transfer):

    confirmation = create_confirmation(
        repository,
        transfer,
    )

    result = repository.mark_confirmed(
        confirmation.id,
        transfer.customer_id,
        confirmed_at=NOW + timedelta(seconds=10),
    )

    assert result.confirmed_at == (
        NOW + timedelta(seconds=10)
    )

    assert result.consumed_at is None


def test_duplicate_confirmation_blocked(
    repository,
    transfer,
):

    confirmation = create_confirmation(
        repository,
        transfer,
    )

    repository.mark_confirmed(
        confirmation.id,
        transfer.customer_id,
        confirmed_at=NOW + timedelta(seconds=10),
    )

    with pytest.raises(ConflictException):

        repository.mark_confirmed(
            confirmation.id,
            transfer.customer_id,
            confirmed_at=NOW + timedelta(seconds=20),
        )


@pytest.mark.parametrize("seconds", [-1, 300, 301])
def test_invalid_confirmation_time(
    repository,
    transfer,
    seconds,
):

    confirmation = create_confirmation(
        repository,
        transfer,
    )

    with pytest.raises(ConflictException):

        repository.mark_confirmed(
            confirmation.id,
            transfer.customer_id,
            confirmed_at=NOW + timedelta(seconds=seconds),
        )


def test_wrong_customer_cannot_confirm(
    repository,
    transfer,
):

    confirmation = create_confirmation(
        repository,
        transfer,
    )

    with pytest.raises(ConflictException):

        repository.mark_confirmed(
            confirmation.id,
            uuid4(),
            confirmed_at=NOW + timedelta(seconds=10),
        )


def test_mark_consumed(repository, transfer):

    confirmation = create_confirmation(
        repository,
        transfer,
    )

    repository.mark_confirmed(
        confirmation.id,
        transfer.customer_id,
        confirmed_at=NOW + timedelta(seconds=10),
    )

    result = repository.mark_consumed(
        confirmation.id,
        transfer.customer_id,
        consumed_at=NOW + timedelta(seconds=20),
    )

    assert result.consumed_at == (
        NOW + timedelta(seconds=20)
    )

    consumed = repository.get_consumed(
        transfer.transaction_id,
        transfer.customer_id,
        for_update=True,
    )

    assert consumed.id == confirmation.id


def test_unconfirmed_consumption_blocked(
    repository,
    transfer,
):

    confirmation = create_confirmation(
        repository,
        transfer,
    )

    with pytest.raises(ConflictException):

        repository.mark_consumed(
            confirmation.id,
            transfer.customer_id,
            consumed_at=NOW + timedelta(seconds=20),
        )


def test_repeated_consumption_blocked(
    repository,
    transfer,
):

    confirmation = create_confirmation(
        repository,
        transfer,
    )

    repository.mark_confirmed(
        confirmation.id,
        transfer.customer_id,
        confirmed_at=NOW + timedelta(seconds=10),
    )

    repository.mark_consumed(
        confirmation.id,
        transfer.customer_id,
        consumed_at=NOW + timedelta(seconds=20),
    )

    with pytest.raises(ConflictException):

        repository.mark_consumed(
            confirmation.id,
            transfer.customer_id,
            consumed_at=NOW + timedelta(seconds=30),
        )


@pytest.mark.parametrize("seconds", [9, 300, 301])
def test_invalid_consumption_time(
    repository,
    transfer,
    seconds,
):

    confirmation = create_confirmation(
        repository,
        transfer,
    )

    repository.mark_confirmed(
        confirmation.id,
        transfer.customer_id,
        confirmed_at=NOW + timedelta(seconds=10),
    )

    with pytest.raises(ConflictException):

        repository.mark_consumed(
            confirmation.id,
            transfer.customer_id,
            consumed_at=NOW + timedelta(seconds=seconds),
        )


def test_wrong_customer_cannot_consume(
    repository,
    transfer,
):

    confirmation = create_confirmation(
        repository,
        transfer,
    )

    repository.mark_confirmed(
        confirmation.id,
        transfer.customer_id,
        confirmed_at=NOW + timedelta(seconds=10),
    )

    with pytest.raises(ConflictException):

        repository.mark_consumed(
            confirmation.id,
            uuid4(),
            consumed_at=NOW + timedelta(seconds=20),
        )


def test_get_consumed_missing(repository, transfer):

    create_confirmation(repository, transfer)

    assert repository.get_consumed(
        transfer.transaction_id,
        transfer.customer_id,
    ) is None


def test_second_confirmation_consumption_blocked(
    repository,
    transfer,
):

    first = create_confirmation(repository, transfer)

    second = create_confirmation(
        repository,
        transfer,
        issued_at=NOW + timedelta(seconds=1),
    )

    for confirmation in (first, second):

        repository.mark_confirmed(
            confirmation.id,
            transfer.customer_id,
            confirmed_at=NOW + timedelta(seconds=10),
        )

    repository.mark_consumed(
        first.id,
        transfer.customer_id,
        consumed_at=NOW + timedelta(seconds=20),
    )

    with pytest.raises(ConflictException):

        repository.mark_consumed(
            second.id,
            transfer.customer_id,
            consumed_at=NOW + timedelta(seconds=30),
        )


# --------------------------------------------------
# Timestamp validation
# --------------------------------------------------


@pytest.mark.parametrize("seconds", [-1, 0, 901])
def test_invalid_validity_period(
    repository,
    transfer,
    seconds,
):

    with pytest.raises(ValueError):

        repository.create(
            transfer=transfer,
            issued_at=NOW,
            expires_at=NOW + timedelta(seconds=seconds),
        )


def test_naive_timestamp_rejected(repository, transfer):

    with pytest.raises(ValueError):

        repository.create(
            transfer=transfer,
            issued_at=NOW.replace(tzinfo=None),
            expires_at=NOW + timedelta(seconds=300),
        )


def test_non_utc_timestamp_rejected(repository, transfer):

    with pytest.raises(ValueError):

        repository.create(
            transfer=transfer,
            issued_at=NOW.astimezone(
                timezone(timedelta(hours=5, minutes=30))
            ),
            expires_at=NOW + timedelta(seconds=300),
        )


# --------------------------------------------------
# Database constraint protection
# --------------------------------------------------


def test_database_rejects_wrong_transaction_owner(
    db_session,
    repository,
    transfer,
):

    other_customer = User(
        full_name="Other Customer",
        email=f"{uuid4().hex}@example.com",
        password_hash="test-only-password-hash",
        role=UserRole.CUSTOMER.value,
        is_active=True,
    )

    db_session.add(other_customer)
    db_session.flush()

    modified = TransferSnapshot(
        **{
            **transfer.model_dump(),
            "customer_id": other_customer.id,
        }
    )

    with pytest.raises(IntegrityError):

        with db_session.begin_nested():

            create_confirmation(
                repository,
                modified,
            )


def test_database_rejects_duplicate_consumption(
    db_session,
    repository,
    transfer,
):

    first = create_confirmation(repository, transfer)

    second = create_confirmation(
        repository,
        transfer,
        issued_at=NOW + timedelta(seconds=1),
    )

    repository.mark_confirmed(
        first.id,
        transfer.customer_id,
        confirmed_at=NOW + timedelta(seconds=10),
    )

    repository.mark_consumed(
        first.id,
        transfer.customer_id,
        consumed_at=NOW + timedelta(seconds=20),
    )

    repository.mark_confirmed(
        second.id,
        transfer.customer_id,
        confirmed_at=NOW + timedelta(seconds=10),
    )

    with pytest.raises(IntegrityError):

        with db_session.begin_nested():

            # Bypass repository validation to test
            # the database constraint directly.

            second.consumed_at = (
                NOW + timedelta(seconds=30)
            )

            db_session.flush()


def test_database_rejects_consumption_without_confirmation(
    db_session,
    repository,
    transfer,
):

    confirmation = create_confirmation(
        repository,
        transfer,
    )

    with pytest.raises(IntegrityError):

        with db_session.begin_nested():

            confirmation.consumed_at = (
                NOW + timedelta(seconds=20)
            )

            db_session.flush()


def test_database_rejects_expired_confirmation(
    db_session,
    repository,
    transfer,
):

    confirmation = create_confirmation(
        repository,
        transfer,
    )

    with pytest.raises(IntegrityError):

        with db_session.begin_nested():

            confirmation.confirmed_at = (
                NOW + timedelta(seconds=300)
            )

            db_session.flush()


def test_consumption_rollback(
    db_session,
    repository,
    transfer,
):

    confirmation = create_confirmation(
        repository,
        transfer,
    )

    confirmation_id = confirmation.id

    repository.mark_confirmed(
        confirmation_id,
        transfer.customer_id,
        confirmed_at=NOW + timedelta(seconds=10),
    )

    with pytest.raises(RuntimeError):

        with db_session.begin_nested():

            repository.mark_consumed(
                confirmation_id,
                transfer.customer_id,
                consumed_at=NOW + timedelta(seconds=20),
            )

            raise RuntimeError("Simulated operation failure.")

    result = repository.get_by_id_and_customer_id(
        confirmation_id,
        transfer.customer_id,
    )

    assert result.confirmed_at is not None
    assert result.consumed_at is None


def test_create_rollback(
    db_session,
    repository,
    transfer,
):

    confirmation_id = None

    with pytest.raises(RuntimeError):

        with db_session.begin_nested():

            confirmation = create_confirmation(
                repository,
                transfer,
            )

            confirmation_id = confirmation.id

            raise RuntimeError("Simulated operation failure.")

    assert confirmation_id is not None

    assert repository.get_by_id_and_customer_id(
        confirmation_id,
        transfer.customer_id,
    ) is None