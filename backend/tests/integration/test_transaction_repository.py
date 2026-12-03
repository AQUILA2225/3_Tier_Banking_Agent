from decimal import Decimal
from uuid import uuid4

import pytest

from sqlalchemy.exc import IntegrityError

from app.core.exceptions import NotFoundException

from app.models import (
    User,
    UserRole,
    Account,
    AccountType,
    AccountStatus,
    Beneficiary,
    TransactionStatus
)

from app.repositories.transaction_repository import (
    TransactionRepository
)

from app.workflows.transaction_states import (
    InvalidTransactionTransition
)


pytestmark = pytest.mark.integration


# --------------------------------------------------
# Fixtures
# --------------------------------------------------

@pytest.fixture
def repository(db_session):

    return TransactionRepository(db_session)


@pytest.fixture
def banking_data(db_session):

    def create_user():

        user = User(
            full_name="Test Customer",
            email=f"{uuid4().hex}@example.com",
            password_hash="!LOGIN_DISABLED",
            role=UserRole.CUSTOMER.value,
            is_active=True
        )

        db_session.add(user)
        db_session.flush()

        return user

    customer_a = create_user()
    customer_b = create_user()

    prefix = str(
        uuid4().int % (10 ** 17)
    ).zfill(17)

    def create_account(user, suffix):

        account = Account(
            user_id=user.id,
            account_number=f"{prefix}{suffix}",
            account_type=AccountType.SAVINGS.value,
            balance=Decimal("100000.00"),
            currency="INR",
            status=AccountStatus.ACTIVE.value
        )

        db_session.add(account)
        db_session.flush()

        return account

    account_a = create_account(customer_a, "001")
    account_b = create_account(customer_b, "002")

    beneficiary_a = Beneficiary(
        user_id=customer_a.id,
        account_id=account_b.id,
        nickname="Recipient B",
        is_active=True
    )

    beneficiary_b = Beneficiary(
        user_id=customer_b.id,
        account_id=account_a.id,
        nickname="Recipient A",
        is_active=True
    )

    db_session.add_all([
        beneficiary_a,
        beneficiary_b
    ])

    db_session.flush()

    return {
        "customer_a": customer_a.id,
        "customer_b": customer_b.id,
        "account_a": account_a.id,
        "account_b": account_b.id,
        "beneficiary_a": beneficiary_a.id,
        "beneficiary_b": beneficiary_b.id
    }


@pytest.fixture
def create_transaction(repository, banking_data):

    def factory(
        *,
        reverse=False,
        idempotency_key=None
    ):

        source = "b" if reverse else "a"
        destination = "a" if reverse else "b"

        return repository.create(
            initiated_by=banking_data[
                f"customer_{source}"
            ],
            source_account_id=banking_data[
                f"account_{source}"
            ],
            destination_account_id=banking_data[
                f"account_{destination}"
            ],
            beneficiary_id=banking_data[
                f"beneficiary_{source}"
            ],
            amount=Decimal("5000.00"),
            idempotency_key=(
                idempotency_key or uuid4()
            ),
            description="Test transfer"
        )

    return factory


@pytest.fixture
def transaction(create_transaction):

    return create_transaction()


# --------------------------------------------------
# Transaction creation
# --------------------------------------------------

def test_create_transaction(
    transaction,
    banking_data
):

    assert transaction.id is not None

    assert transaction.initiated_by == (
        banking_data["customer_a"]
    )

    assert transaction.source_account_id == (
        banking_data["account_a"]
    )

    assert transaction.destination_account_id == (
        banking_data["account_b"]
    )

    assert transaction.beneficiary_id == (
        banking_data["beneficiary_a"]
    )

    assert transaction.amount == Decimal("5000.00")
    assert transaction.currency == "INR"
    assert transaction.status == TransactionStatus.PENDING
    assert transaction.failure_code is None
    assert transaction.created_at is not None


# --------------------------------------------------
# Transaction retrieval
# --------------------------------------------------

@pytest.mark.parametrize(
    "for_update",
    [False, True]
)
def test_get_by_id(
    repository,
    transaction,
    for_update
):

    result = repository.get_by_id(
        transaction.id,
        for_update=for_update
    )

    assert result is not None
    assert result.id == transaction.id


def test_get_missing_transaction(repository):

    assert repository.get_by_id(uuid4()) is None


@pytest.mark.parametrize(
    "for_update",
    [False, True]
)
def test_get_owned_transaction(
    repository,
    transaction,
    banking_data,
    for_update
):

    result = repository.get_by_id_and_user_id(
        transaction.id,
        banking_data["customer_a"],
        for_update=for_update
    )

    assert result is not None
    assert result.id == transaction.id


def test_foreign_transaction(
    repository,
    transaction,
    banking_data
):

    result = repository.get_by_id_and_user_id(
        transaction.id,
        banking_data["customer_b"]
    )

    assert result is None


def test_missing_owned_transaction(
    repository,
    banking_data
):

    result = repository.get_by_id_and_user_id(
        uuid4(),
        banking_data["customer_a"]
    )

    assert result is None


# --------------------------------------------------
# Idempotency lookup
# --------------------------------------------------

@pytest.mark.parametrize(
    "for_update",
    [False, True]
)
def test_get_by_idempotency_key(
    repository,
    transaction,
    banking_data,
    for_update
):

    result = repository.get_by_idempotency_key(
        banking_data["customer_a"],
        transaction.idempotency_key,
        for_update=for_update
    )

    assert result is not None
    assert result.id == transaction.id


def test_missing_idempotency_key(
    repository,
    banking_data
):

    result = repository.get_by_idempotency_key(
        banking_data["customer_a"],
        uuid4()
    )

    assert result is None


def test_foreign_idempotency_key(
    repository,
    transaction,
    banking_data
):

    result = repository.get_by_idempotency_key(
        banking_data["customer_b"],
        transaction.idempotency_key
    )

    assert result is None


def test_duplicate_idempotency_key(
    db_session,
    transaction,
    create_transaction
):

    with pytest.raises(IntegrityError):

        with db_session.begin_nested():

            create_transaction(
                idempotency_key=(
                    transaction.idempotency_key
                )
            )


def test_same_key_different_customers(
    transaction,
    create_transaction
):

    other = create_transaction(
        reverse=True,
        idempotency_key=transaction.idempotency_key
    )

    assert other.id != transaction.id

    assert other.initiated_by != (
        transaction.initiated_by
    )

    assert other.idempotency_key == (
        transaction.idempotency_key
    )


# --------------------------------------------------
# Transaction history
# --------------------------------------------------

def test_list_owned_transactions(
    repository,
    transaction,
    create_transaction,
    banking_data
):

    other = create_transaction(reverse=True)

    records = repository.list_by_user_id(
        banking_data["customer_a"]
    )

    assert len(records) == 1
    assert records[0].id == transaction.id
    assert records[0].id != other.id


def test_empty_transaction_history(
    repository,
    banking_data
):

    records = repository.list_by_user_id(
        banking_data["customer_a"]
    )

    assert records == []


def test_transaction_ordering(
    repository,
    create_transaction,
    banking_data
):

    created = [
        create_transaction()
        for _ in range(3)
    ]

    expected = sorted(
        created,
        key=lambda item: (
            item.created_at,
            item.id
        ),
        reverse=True
    )

    records = repository.list_by_user_id(
        banking_data["customer_a"]
    )

    assert [item.id for item in records] == [
        item.id for item in expected
    ]


def test_transaction_pagination(
    repository,
    create_transaction,
    banking_data
):

    for _ in range(5):
        create_transaction()

    user_id = banking_data["customer_a"]

    first = repository.list_by_user_id(
        user_id,
        limit=2,
        offset=0
    )

    second = repository.list_by_user_id(
        user_id,
        limit=2,
        offset=2
    )

    third = repository.list_by_user_id(
        user_id,
        limit=2,
        offset=4
    )

    ids = [
        item.id
        for item in first + second + third
    ]

    assert len(first) == 2
    assert len(second) == 2
    assert len(third) == 1
    assert len(set(ids)) == 5


def test_offset_beyond_history(
    repository,
    transaction,
    banking_data
):

    records = repository.list_by_user_id(
        banking_data["customer_a"],
        offset=100
    )

    assert records == []


@pytest.mark.parametrize(
    "limit, offset",
    [
        (0, 0),
        (101, 0),
        (20, -1)
    ]
)
def test_invalid_pagination(
    repository,
    banking_data,
    limit,
    offset
):

    with pytest.raises(ValueError):

        repository.list_by_user_id(
            banking_data["customer_a"],
            limit=limit,
            offset=offset
        )


# --------------------------------------------------
# Transaction count
# --------------------------------------------------

def test_count_owned_transactions(
    repository,
    create_transaction,
    banking_data
):

    create_transaction()
    create_transaction()
    create_transaction(reverse=True)

    assert repository.count_by_user_id(
        banking_data["customer_a"]
    ) == 2

    assert repository.count_by_user_id(
        banking_data["customer_b"]
    ) == 1


def test_count_empty_transactions(
    repository,
    banking_data
):

    assert repository.count_by_user_id(
        banking_data["customer_a"]
    ) == 0


# --------------------------------------------------
# Controlled state updates
# --------------------------------------------------

def test_update_status(
    repository,
    transaction
):

    result = repository.update_status(
        transaction.id,
        TransactionStatus.PENDING_REVIEW
    )

    assert result.status == (
        TransactionStatus.PENDING_REVIEW
    )

    persisted = repository.get_by_id(
        transaction.id
    )

    assert persisted.status == (
        TransactionStatus.PENDING_REVIEW
    )


def test_invalid_status_transition(
    repository,
    transaction
):

    with pytest.raises(
        InvalidTransactionTransition
    ):

        repository.update_status(
            transaction.id,
            TransactionStatus.COMPLETED
        )

    assert transaction.status == (
        TransactionStatus.PENDING
    )


def test_terminal_state_protection(
    repository,
    transaction
):

    repository.update_status(
        transaction.id,
        TransactionStatus.REJECTED
    )

    with pytest.raises(
        InvalidTransactionTransition
    ):

        repository.update_status(
            transaction.id,
            TransactionStatus.APPROVED
        )

    assert transaction.status == (
        TransactionStatus.REJECTED
    )


def test_failed_transaction(
    repository,
    transaction
):

    result = repository.update_status(
        transaction.id,
        TransactionStatus.FAILED,
        failure_code="VALIDATION_FAILED"
    )

    assert result.status == TransactionStatus.FAILED

    assert result.failure_code == (
        "VALIDATION_FAILED"
    )


@pytest.mark.parametrize(
    "failure_code",
    [None, "", "   "]
)
def test_failed_requires_failure_code(
    repository,
    transaction,
    failure_code
):

    with pytest.raises(ValueError):

        repository.update_status(
            transaction.id,
            TransactionStatus.FAILED,
            failure_code=failure_code
        )

    assert transaction.status == (
        TransactionStatus.PENDING
    )


def test_unexpected_failure_code(
    repository,
    transaction
):

    with pytest.raises(ValueError):

        repository.update_status(
            transaction.id,
            TransactionStatus.APPROVED,
            failure_code="INVALID_CODE"
        )


def test_update_missing_transaction(repository):

    with pytest.raises(NotFoundException):

        repository.update_status(
            uuid4(),
            TransactionStatus.APPROVED
        )


# --------------------------------------------------
# Financial safety and rollback
# --------------------------------------------------

def test_repository_preserves_balances(
    db_session,
    transaction,
    banking_data
):

    source = db_session.get(
        Account,
        banking_data["account_a"]
    )

    destination = db_session.get(
        Account,
        banking_data["account_b"]
    )

    assert source.balance == Decimal("100000.00")
    assert destination.balance == Decimal("100000.00")


def test_transaction_creation_rollback(
    db_session,
    repository,
    create_transaction
):

    savepoint = db_session.begin_nested()

    transaction = create_transaction()

    transaction_id = transaction.id

    savepoint.rollback()

    assert repository.get_by_id(
        transaction_id
    ) is None


def test_status_update_rollback(
    db_session,
    repository,
    transaction
):

    transaction_id = transaction.id

    savepoint = db_session.begin_nested()

    repository.update_status(
        transaction_id,
        TransactionStatus.APPROVED
    )

    savepoint.rollback()

    restored = repository.get_by_id(
        transaction_id
    )

    assert restored.status == (
        TransactionStatus.PENDING
    )