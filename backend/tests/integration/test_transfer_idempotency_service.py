from decimal import Decimal
from uuid import uuid4

import pytest

from sqlalchemy.exc import IntegrityError

from app.core.exceptions import (
    BadRequestException,
    ForbiddenException,
    UnauthorizedException
)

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

from app.schemas.transaction import TransferRequest

from app.services.transfer_idempotency_service import (
    TransferIdempotencyService,
    IdempotencyConflictException
)


pytestmark = pytest.mark.integration


# --------------------------------------------------
# Fixtures
# --------------------------------------------------

@pytest.fixture
def service(db_session):

    return TransferIdempotencyService(db_session)


@pytest.fixture
def repository(db_session):

    return TransactionRepository(db_session)


@pytest.fixture
def banking_data(db_session):

    def create_user():

        user = User(
            full_name="Test Customer",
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

    source = create_account(customer, "001")

    destination = create_account(recipient, "002")

    alternate_source = create_account(
        customer, "003"
    )

    alternate_destination = create_account(
        recipient, "004"
    )

    def create_beneficiary(user, account):

        beneficiary = Beneficiary(
            user_id=user.id,
            account_id=account.id,
            nickname="Test recipient",
            is_active=True
        )

        db_session.add(beneficiary)
        db_session.flush()

        return beneficiary

    beneficiary = create_beneficiary(
        customer,
        destination
    )

    alternate_beneficiary = create_beneficiary(
        customer,
        alternate_destination
    )

    reverse_beneficiary = create_beneficiary(
        recipient,
        source
    )

    return {
        "customer": customer,
        "recipient": recipient,
        "source": source,
        "destination": destination,
        "alternate_source": alternate_source,
        "beneficiary": beneficiary,
        "alternate_beneficiary": alternate_beneficiary,
        "reverse_beneficiary": reverse_beneficiary
    }


@pytest.fixture
def transfer_request(banking_data):

    return TransferRequest(
        source_account_id=banking_data["source"].id,
        beneficiary_id=banking_data["beneficiary"].id,
        amount="5000.00",
        idempotency_key=uuid4(),
        description="Test transfer"
    )


@pytest.fixture
def submit(service, banking_data, transfer_request):

    def run(**changes):

        payload = transfer_request.model_dump()

        payload.update(changes)

        request = TransferRequest(**payload)

        return service.create_or_get(
            user_id=banking_data["customer"].id,
            request=request
        )

    return run


# --------------------------------------------------
# Transaction creation
# --------------------------------------------------

def test_create_new_transaction(
    submit,
    repository,
    banking_data
):

    result = submit()

    assert result.created is True

    assert result.transaction.status == (
        TransactionStatus.PENDING
    )

    assert result.transaction.amount == (
        Decimal("5000.00")
    )

    assert repository.count_by_user_id(
        banking_data["customer"].id
    ) == 1


# --------------------------------------------------
# Safe request retries
# --------------------------------------------------

def test_same_request_returns_existing(
    submit,
    repository,
    banking_data
):

    first = submit()

    second = submit()

    assert first.created is True
    assert second.created is False

    assert first.transaction.id == (
        second.transaction.id
    )

    assert repository.count_by_user_id(
        banking_data["customer"].id
    ) == 1


@pytest.mark.parametrize(
    "amount",
    ["5000", "5000.0", "5000.00", 5000]
)
def test_normalized_amount_replay(
    submit,
    amount
):

    first = submit()

    second = submit(amount=amount)

    assert second.created is False

    assert first.transaction.id == (
        second.transaction.id
    )


def test_normalized_description_replay(submit):

    first = submit()

    second = submit(
        description="  Test transfer  "
    )

    assert second.created is False

    assert first.transaction.id == (
        second.transaction.id
    )


def test_multiple_retries(
    submit,
    repository,
    banking_data
):

    first = submit()

    for _ in range(5):

        result = submit()

        assert result.created is False

        assert result.transaction.id == (
            first.transaction.id
        )

    assert repository.count_by_user_id(
        banking_data["customer"].id
    ) == 1


# --------------------------------------------------
# Conflicting request payloads
# --------------------------------------------------

@pytest.mark.parametrize(
    "field",
    [
        "amount",
        "source_account_id",
        "beneficiary_id",
        "description"
    ]
)
def test_same_key_different_payload(
    submit,
    banking_data,
    repository,
    field
):

    first = submit()

    changes = {
        "amount": "6000.00",

        "source_account_id": (
            banking_data["alternate_source"].id
        ),

        "beneficiary_id": (
            banking_data["alternate_beneficiary"].id
        ),

        "description": "Different transfer"
    }

    with pytest.raises(
        IdempotencyConflictException
    ) as exc_info:

        submit(**{
            field: changes[field]
        })

    assert exc_info.value.status_code == 409

    assert repository.count_by_user_id(
        banking_data["customer"].id
    ) == 1

    original = repository.get_by_id(
        first.transaction.id
    )

    assert original.amount == Decimal("5000.00")


def test_different_key_creates_new_transaction(
    submit,
    repository,
    banking_data
):

    first = submit()

    second = submit(
        idempotency_key=uuid4()
    )

    assert second.created is True

    assert first.transaction.id != (
        second.transaction.id
    )

    assert repository.count_by_user_id(
        banking_data["customer"].id
    ) == 2


# --------------------------------------------------
# Customer isolation
# --------------------------------------------------

def test_same_key_different_customers(
    service,
    submit,
    transfer_request,
    banking_data
):

    first = submit()

    reverse_request = TransferRequest(
        source_account_id=(
            banking_data["destination"].id
        ),
        beneficiary_id=(
            banking_data["reverse_beneficiary"].id
        ),
        amount="5000.00",
        idempotency_key=(
            transfer_request.idempotency_key
        )
    )

    second = service.create_or_get(
        user_id=banking_data["recipient"].id,
        request=reverse_request
    )

    assert second.created is True

    assert first.transaction.id != (
        second.transaction.id
    )


# --------------------------------------------------
# Replay after mutable resource changes
# --------------------------------------------------

def test_replay_after_balance_change(
    db_session,
    banking_data,
    submit
):

    first = submit()

    banking_data["source"].balance = Decimal("0.00")

    db_session.flush()

    second = submit()

    assert second.created is False

    assert first.transaction.id == (
        second.transaction.id
    )


def test_replay_after_beneficiary_deactivation(
    db_session,
    banking_data,
    submit
):

    first = submit()

    banking_data["beneficiary"].is_active = False

    db_session.flush()

    second = submit()

    assert second.created is False

    assert first.transaction.id == (
        second.transaction.id
    )


def test_replay_after_account_frozen(
    db_session,
    banking_data,
    submit
):

    first = submit()

    banking_data["source"].status = (
        AccountStatus.FROZEN.value
    )

    db_session.flush()

    second = submit()

    assert second.created is False

    assert first.transaction.id == (
        second.transaction.id
    )


@pytest.mark.parametrize(
    "status",
    [
        TransactionStatus.PENDING_REVIEW,
        TransactionStatus.APPROVED,
        TransactionStatus.REJECTED,
        TransactionStatus.FAILED
    ]
)
def test_replay_preserves_transaction_status(
    repository,
    submit,
    status
):

    first = submit()

    repository.update_status(
        first.transaction.id,
        status,
        failure_code=(
            "VALIDATION_FAILED"
            if status == TransactionStatus.FAILED
            else None
        )
    )

    second = submit()

    assert second.created is False

    assert second.transaction.status == status

    assert first.transaction.id == (
        second.transaction.id
    )


# --------------------------------------------------
# Authorization on replay
# --------------------------------------------------

@pytest.mark.parametrize(
    "change",
    ["inactive", "disabled"]
)
def test_unauthorized_customer_cannot_replay(
    db_session,
    banking_data,
    submit,
    change
):

    submit()

    customer = banking_data["customer"]

    if change == "inactive":

        customer.is_active = False

    else:

        customer.password_hash = "!LOGIN_DISABLED"

    db_session.flush()

    with pytest.raises(UnauthorizedException):

        submit()


def test_non_customer_cannot_replay(
    db_session,
    banking_data,
    submit
):

    submit()

    banking_data["customer"].role = (
        UserRole.REVIEWER.value
    )

    db_session.flush()

    with pytest.raises(ForbiddenException):

        submit()


# --------------------------------------------------
# Invalid new transfer
# --------------------------------------------------

def test_invalid_transfer_not_created(
    submit,
    repository,
    banking_data
):

    with pytest.raises(BadRequestException):

        submit(amount="100000.01")

    assert repository.count_by_user_id(
        banking_data["customer"].id
    ) == 0


# --------------------------------------------------
# Database uniqueness conflict recovery
# --------------------------------------------------

def test_duplicate_insert_recovery(
    monkeypatch,
    service,
    submit,
    repository,
    banking_data
):

    first = submit()

    original_lookup = (
        service.transactions.get_by_idempotency_key
    )

    lookup_count = 0

    def simulated_lookup(*args, **kwargs):

        nonlocal lookup_count

        lookup_count += 1

        if lookup_count == 1:
            return None

        return original_lookup(*args, **kwargs)

    monkeypatch.setattr(
        service.transactions,
        "get_by_idempotency_key",
        simulated_lookup
    )

    # Force a real PostgreSQL duplicate-key error
    # by simulating an initial lookup miss.

    second = submit()

    assert lookup_count == 2

    assert second.created is False

    assert first.transaction.id == (
        second.transaction.id
    )

    assert repository.count_by_user_id(
        banking_data["customer"].id
    ) == 1


def test_unrelated_integrity_error_propagates(
    monkeypatch,
    service,
    submit,
    repository,
    banking_data
):

    original_create = service.transactions.create

    def invalid_create(**kwargs):

        # Force a database foreign-key violation.

        kwargs["destination_account_id"] = uuid4()

        return original_create(**kwargs)

    monkeypatch.setattr(
        service.transactions,
        "create",
        invalid_create
    )

    with pytest.raises(IntegrityError):

        submit()

    assert repository.count_by_user_id(
        banking_data["customer"].id
    ) == 0


# --------------------------------------------------
# Transaction boundaries
# --------------------------------------------------

def test_requires_active_transaction(
    db_session,
    service,
    banking_data,
    transfer_request
):

    user_id = banking_data["customer"].id

    db_session.commit()

    assert not db_session.in_transaction()

    with pytest.raises(
        RuntimeError,
        match="active database transaction"
    ):

        service.create_or_get(
            user_id,
            transfer_request
        )


def test_caller_can_rollback_creation(
    db_session,
    repository,
    submit
):

    savepoint = db_session.begin_nested()

    result = submit()

    transaction_id = result.transaction.id

    savepoint.rollback()

    assert repository.get_by_id(
        transaction_id
    ) is None


# --------------------------------------------------
# Financial safety
# --------------------------------------------------

def test_retries_preserve_account_balances(
    db_session,
    banking_data,
    submit
):

    submit()
    submit()
    submit()

    source = banking_data["source"]

    destination = banking_data["destination"]

    db_session.refresh(source)
    db_session.refresh(destination)

    assert source.balance == Decimal("100000.00")

    assert destination.balance == Decimal("100000.00")