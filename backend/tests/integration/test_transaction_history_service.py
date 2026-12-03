from decimal import Decimal
from uuid import uuid4

import pytest

from sqlalchemy import event

from app.core.exceptions import (
    BadRequestException,
    ForbiddenException,
    NotFoundException,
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

from app.services.transfer_service import TransferService

from app.services.transaction_history_service import (
    TransactionHistoryService
)


pytestmark = pytest.mark.integration


# --------------------------------------------------
# Fixtures
# --------------------------------------------------

@pytest.fixture
def service(db_session):

    return TransactionHistoryService(db_session)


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

    reverse_beneficiary = create_beneficiary(
        recipient,
        source
    )

    data = {
        "customer_id": customer.id,
        "recipient_id": recipient.id,
        "source_id": source.id,
        "destination_id": destination.id,
        "beneficiary_id": beneficiary.id,
        "reverse_beneficiary_id": (
            reverse_beneficiary.id
        )
    }

    db_session.commit()

    return data


@pytest.fixture
def create_transaction(db_session, banking_data):

    def factory(
        *,
        reverse=False,
        amount="5000.00"
    ):

        if reverse:

            user_id = banking_data["recipient_id"]

            source_id = banking_data["destination_id"]

            beneficiary_id = banking_data[
                "reverse_beneficiary_id"
            ]

        else:

            user_id = banking_data["customer_id"]

            source_id = banking_data["source_id"]

            beneficiary_id = banking_data[
                "beneficiary_id"
            ]

        request = TransferRequest(
            source_account_id=source_id,
            beneficiary_id=beneficiary_id,
            amount=amount,
            idempotency_key=uuid4(),
            description="Test transfer"
        )

        result = TransferService(
            db_session
        ).initiate_transfer(
            user_id=user_id,
            request=request
        )

        return result.transaction

    return factory


# --------------------------------------------------
# Transaction history
# --------------------------------------------------

def test_empty_history(service, banking_data):

    result = service.list_transactions(
        banking_data["customer_id"]
    )

    assert result.transactions == ()
    assert result.total == 0
    assert result.limit == 20
    assert result.offset == 0


def test_customer_history(
    service,
    banking_data,
    create_transaction
):

    first = create_transaction()
    second = create_transaction()

    result = service.list_transactions(
        banking_data["customer_id"]
    )

    assert result.total == 2

    assert {
        transaction.id
        for transaction in result.transactions
    } == {first.id, second.id}


def test_history_excludes_foreign_transactions(
    service,
    banking_data,
    create_transaction
):

    own = create_transaction()

    foreign = create_transaction(reverse=True)

    result = service.list_transactions(
        banking_data["customer_id"]
    )

    assert result.total == 1

    assert result.transactions[0].id == own.id

    assert result.transactions[0].id != foreign.id


def test_history_ordering(
    service,
    banking_data,
    create_transaction
):

    transactions = [
        create_transaction()
        for _ in range(3)
    ]

    expected = sorted(
        transactions,
        key=lambda transaction: (
            transaction.created_at,
            transaction.id
        ),
        reverse=True
    )

    result = service.list_transactions(
        banking_data["customer_id"]
    )

    assert [
        transaction.id
        for transaction in result.transactions
    ] == [
        transaction.id
        for transaction in expected
    ]


# --------------------------------------------------
# Pagination
# --------------------------------------------------

def test_pagination(
    service,
    banking_data,
    create_transaction
):

    for _ in range(5):

        create_transaction()

    user_id = banking_data["customer_id"]

    first = service.list_transactions(
        user_id,
        limit=2,
        offset=0
    )

    second = service.list_transactions(
        user_id,
        limit=2,
        offset=2
    )

    third = service.list_transactions(
        user_id,
        limit=2,
        offset=4
    )

    assert first.total == 5
    assert second.total == 5
    assert third.total == 5

    assert len(first.transactions) == 2
    assert len(second.transactions) == 2
    assert len(third.transactions) == 1

    combined = (
        first.transactions
        + second.transactions
        + third.transactions
    )

    assert len({
        transaction.id
        for transaction in combined
    }) == 5


@pytest.mark.parametrize(
    "offset",
    [1, 100]
)
def test_empty_page_preserves_total(
    service,
    banking_data,
    create_transaction,
    offset
):

    create_transaction()

    result = service.list_transactions(
        banking_data["customer_id"],
        limit=10,
        offset=offset
    )

    assert result.transactions == ()
    assert result.total == 1
    assert result.offset == offset


@pytest.mark.parametrize(
    "limit",
    [1, 100]
)
def test_valid_limit_boundaries(
    service,
    banking_data,
    limit
):

    result = service.list_transactions(
        banking_data["customer_id"],
        limit=limit
    )

    assert result.limit == limit


@pytest.mark.parametrize(
    "limit",
    [0, -1, 101, True, 1.5, "20"]
)
def test_invalid_limit(
    service,
    banking_data,
    limit
):

    with pytest.raises(BadRequestException):

        service.list_transactions(
            banking_data["customer_id"],
            limit=limit
        )


@pytest.mark.parametrize(
    "offset",
    [-1, True, 1.5, "0", 2147483648]
)
def test_invalid_offset(
    service,
    banking_data,
    offset
):

    with pytest.raises(BadRequestException):

        service.list_transactions(
            banking_data["customer_id"],
            offset=offset
        )


# --------------------------------------------------
# Transaction details
# --------------------------------------------------

def test_get_transaction(
    service,
    banking_data,
    create_transaction
):

    transaction = create_transaction()

    result = service.get_transaction(
        banking_data["customer_id"],
        transaction.id
    )

    assert result.id == transaction.id

    assert result.amount == Decimal("5000.00")

    assert result.currency == "INR"

    assert result.status == TransactionStatus.PENDING


def test_missing_transaction(
    service,
    banking_data
):

    with pytest.raises(NotFoundException):

        service.get_transaction(
            banking_data["customer_id"],
            uuid4()
        )


def test_foreign_transaction(
    service,
    banking_data,
    create_transaction
):

    transaction = create_transaction(reverse=True)

    with pytest.raises(NotFoundException):

        service.get_transaction(
            banking_data["customer_id"],
            transaction.id
        )


# --------------------------------------------------
# Transaction status tracking
# --------------------------------------------------

@pytest.mark.parametrize(
    "status",
    [
        TransactionStatus.PENDING_REVIEW,
        TransactionStatus.APPROVED,
        TransactionStatus.REJECTED,
        TransactionStatus.FAILED
    ]
)
def test_latest_transaction_status(
    db_session,
    service,
    banking_data,
    create_transaction,
    status
):

    transaction = create_transaction()

    with db_session.begin():

        TransactionRepository(
            db_session
        ).update_status(
            transaction_id=transaction.id,
            target_status=status,
            failure_code=(
                "VALIDATION_FAILED"
                if status == TransactionStatus.FAILED
                else None
            )
        )

    result = service.get_transaction(
        banking_data["customer_id"],
        transaction.id
    )

    assert result.status == status

    history = service.list_transactions(
        banking_data["customer_id"]
    )

    assert history.transactions[0].status == status


def test_completed_transaction_status(
    db_session,
    service,
    banking_data,
    create_transaction
):

    transaction = create_transaction()

    with db_session.begin():

        TransactionRepository(
            db_session
        ).update_status(
            transaction_id=transaction.id,
            target_status=TransactionStatus.APPROVED
        )

    # Internal test-only execution.

    TransferService(
        db_session
    )._execute_approved_transfer(
        banking_data["customer_id"],
        transaction.id
    )

    result = service.get_transaction(
        banking_data["customer_id"],
        transaction.id
    )

    assert result.status == TransactionStatus.COMPLETED


# --------------------------------------------------
# Customer authorization
# --------------------------------------------------

@pytest.mark.parametrize(
    "change, expected_exception",
    [
        ("inactive", UnauthorizedException),
        ("disabled", UnauthorizedException),
        ("reviewer", ForbiddenException),
        ("admin", ForbiddenException)
    ]
)
def test_unauthorized_customer(
    db_session,
    service,
    banking_data,
    create_transaction,
    change,
    expected_exception
):

    transaction = create_transaction()

    user_id = banking_data["customer_id"]

    with db_session.begin():

        user = db_session.get(
            User,
            user_id
        )

        if change == "inactive":

            user.is_active = False

        elif change == "disabled":

            user.password_hash = "!LOGIN_DISABLED"

        elif change == "reviewer":

            user.role = UserRole.REVIEWER.value

        else:

            user.role = UserRole.ADMIN.value

    with pytest.raises(expected_exception):

        service.list_transactions(user_id)

    with pytest.raises(expected_exception):

        service.get_transaction(
            user_id,
            transaction.id
        )


def test_missing_customer(service):

    with pytest.raises(UnauthorizedException):

        service.list_transactions(uuid4())


# --------------------------------------------------
# Query consistency and read-only behavior
# --------------------------------------------------

def test_single_statement_pagination(
    db_session,
    service,
    banking_data,
    create_transaction
):

    create_transaction()

    connection = db_session.get_bind()

    statements = []

    def track_statement(
        conn,
        cursor,
        statement,
        parameters,
        context,
        executemany
    ):

        normalized = statement.lower().strip()

        if (
            normalized.startswith("select")
            and "transactions" in normalized
        ):

            statements.append(normalized)

    event.listen(
        connection,
        "before_cursor_execute",
        track_statement
    )

    try:

        result = service.list_transactions(
            banking_data["customer_id"]
        )

    finally:

        event.remove(
            connection,
            "before_cursor_execute",
            track_statement
        )

    assert result.total == 1

    assert len(statements) == 1

    assert "count(" in statements[0]

    assert "left outer join" in statements[0]


def test_history_preserves_balances(
    db_session,
    service,
    banking_data,
    create_transaction
):

    transaction = create_transaction()

    service.list_transactions(
        banking_data["customer_id"]
    )

    service.get_transaction(
        banking_data["customer_id"],
        transaction.id
    )

    with db_session.begin():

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

        assert source.balance == Decimal("100000.00")

        assert destination.balance == Decimal(
            "100000.00"
        )


def test_response_excludes_internal_fields(
    service,
    banking_data,
    create_transaction
):

    transaction = create_transaction()

    result = service.get_transaction(
        banking_data["customer_id"],
        transaction.id
    )

    payload = result.model_dump()

    assert "initiated_by" not in payload
    assert "destination_account_id" not in payload
    assert "idempotency_key" not in payload
    assert "failure_code" not in payload


# --------------------------------------------------
# Transaction boundaries
# --------------------------------------------------

def test_requires_clean_session(
    db_session,
    service,
    banking_data
):

    with db_session.begin():

        with pytest.raises(
            RuntimeError,
            match="clean database session"
        ):

            service.list_transactions(
                banking_data["customer_id"]
            )

        with pytest.raises(
            RuntimeError,
            match="clean database session"
        ):

            service.get_transaction(
                banking_data["customer_id"],
                uuid4()
            )