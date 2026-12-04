from decimal import Decimal
from uuid import uuid4

import pytest

from sqlalchemy import func, select

from app.core.exceptions import (
    BadRequestException,
    ConflictException,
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
    Transaction,
    TransactionStatus,
    AuditLog,
    TransferConfirmation
)

from app.repositories.transaction_repository import (
    TransactionRepository
)

from app.schemas.transaction import (
    TransferRequest,
    MAX_TRANSFER_AMOUNT
)

from app.services.transfer_execution_service import (
    TransferExecutionService
)

from app.services.transfer_idempotency_service import (
    TransferIdempotencyService
)
from tests.integration.approval_helpers import approve_for_test

pytestmark = pytest.mark.integration


# --------------------------------------------------
# Fixtures
# --------------------------------------------------

@pytest.fixture
def service(db_session):

    return TransferExecutionService(db_session)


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

    def create_account(user, suffix, balance):

        account = Account(
            user_id=user.id,
            account_number=f"{prefix}{suffix}",
            account_type=AccountType.SAVINGS.value,
            balance=Decimal(balance),
            currency="INR",
            status=AccountStatus.ACTIVE.value
        )

        db_session.add(account)
        db_session.flush()

        return account

    source = create_account(
        customer, "001", "100000.00"
    )

    destination = create_account(
        recipient, "002", "50000.00"
    )

    beneficiary = Beneficiary(
        user_id=customer.id,
        account_id=destination.id,
        nickname="Test recipient",
        is_active=True
    )

    db_session.add(beneficiary)
    db_session.flush()

    data = {
        "customer_id": customer.id,
        "recipient_id": recipient.id,
        "source_id": source.id,
        "destination_id": destination.id,
        "beneficiary_id": beneficiary.id
    }

    db_session.commit()

    return data


@pytest.fixture
def create_intent(db_session, banking_data):

    def factory(
        *,
        amount="5000.00",
        status=TransactionStatus.APPROVED
    ):

        request = TransferRequest(
            source_account_id=banking_data["source_id"],
            beneficiary_id=banking_data["beneficiary_id"],
            amount=amount,
            idempotency_key=uuid4(),
            description="Test transfer"
        )

        with db_session.begin():

            result = (
                TransferIdempotencyService(
                    db_session
                ).create_or_get(
                    banking_data["customer_id"],
                    request
                )
            )

            transaction_id = result.transaction.id

            if status == TransactionStatus.APPROVED:
                approve_for_test(db_session, transaction_id)
            elif status != TransactionStatus.PENDING:
                TransactionRepository(
                    db_session
                ).update_status(
                    transaction_id,
                    status,
                    failure_code=(
                        "VALIDATION_FAILED"
                        if status == TransactionStatus.FAILED
                        else None
                    )
                )
        return transaction_id, request
    return factory

@pytest.fixture
def approved_transaction(create_intent):
    transaction_id, _ = create_intent()
    return transaction_id

@pytest.fixture
def execute(service, banking_data):

    def run(transaction_id, **kwargs):

        return service.execute_approved(
            user_id=banking_data["customer_id"],
            transaction_id=transaction_id,
            **kwargs
        )

    return run


# --------------------------------------------------
# Verification helpers
# --------------------------------------------------

def read_balances(db_session, banking_data):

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

        return source.balance, destination.balance


def read_status(db_session, transaction_id):

    with db_session.begin():

        transaction = db_session.get(
            Transaction,
            transaction_id,
            populate_existing=True
        )

        return transaction.status


def count_execution_audits(
    db_session,
    transaction_id
):

    with db_session.begin():

        statement = select(
            func.count(AuditLog.id)
        ).where(
            AuditLog.transaction_id == transaction_id,
            AuditLog.action == "TRANSFER_COMPLETED"
        )

        return db_session.scalar(statement)


def assert_unchanged(
    db_session,
    banking_data,
    transaction_id,
    expected_balances=(
        Decimal("100000.00"),
        Decimal("50000.00")
    )
):

    assert read_balances(
        db_session,
        banking_data
    ) == expected_balances

    assert read_status(
        db_session,
        transaction_id
    ) == TransactionStatus.APPROVED

    assert count_execution_audits(
        db_session,
        transaction_id
    ) == 0


# --------------------------------------------------
# Successful execution
# --------------------------------------------------

def test_successful_transfer(
    db_session,
    banking_data,
    approved_transaction,
    execute
):

    result = execute(approved_transaction)

    assert result.status == TransactionStatus.COMPLETED

    assert result.amount == Decimal("5000.00")

    assert read_balances(
        db_session,
        banking_data
    ) == (
        Decimal("95000.00"),
        Decimal("55000.00")
    )

    assert read_status(
        db_session,
        approved_transaction
    ) == TransactionStatus.COMPLETED


def test_total_balance_is_preserved(
    db_session,
    banking_data,
    approved_transaction,
    execute
):

    before = sum(
        read_balances(db_session, banking_data)
    )

    execute(approved_transaction)

    after = sum(
        read_balances(db_session, banking_data)
    )

    assert before == after


@pytest.mark.parametrize(
    "amount, expected_source, expected_destination",
    [
        ("0.01", "99999.99", "50000.01"),
        ("100000.00", "0.00", "150000.00"),
        ("1234.56", "98765.44", "51234.56")
    ]
)
def test_exact_decimal_transfer(
    db_session,
    banking_data,
    create_intent,
    execute,
    amount,
    expected_source,
    expected_destination
):

    transaction_id, _ = create_intent(
        amount=amount
    )

    execute(transaction_id)

    assert read_balances(
        db_session,
        banking_data
    ) == (
        Decimal(expected_source),
        Decimal(expected_destination)
    )


# --------------------------------------------------
# Transactional audit logging
# --------------------------------------------------

def test_execution_audit(
    db_session,
    banking_data,
    approved_transaction,
    execute
):

    request_id = uuid4()

    execute(
        approved_transaction,
        request_id=request_id
    )

    with db_session.begin():

        statement = select(AuditLog).where(
            AuditLog.transaction_id
            == approved_transaction,

            AuditLog.action
            == "TRANSFER_COMPLETED"
        )

        audit = db_session.scalars(
            statement
        ).one()

        assert audit.user_id == (
            banking_data["customer_id"]
        )

        assert audit.request_id == request_id

        assert audit.entity_id == (
            approved_transaction
        )

        assert audit.entity_type == "TRANSACTION"

        confirmation = db_session.scalars(
            select(TransferConfirmation).where(
                TransferConfirmation.transaction_id == approved_transaction,
                TransferConfirmation.customer_id == banking_data["customer_id"],
                TransferConfirmation.consumed_at.is_not(None),
            )
        ).one()

        assert confirmation.confirmed_at is not None

        assert audit.event_details == {
            "category": "FUND_TRANSFER",
            "amount": "5000.00",
            "currency": "INR",
            "confirmation_id": str(confirmation.id),
            "confirmation_verified": True,
        }


# --------------------------------------------------
# Duplicate execution prevention
# --------------------------------------------------

def test_completed_transaction_cannot_execute_twice(
    db_session,
    banking_data,
    approved_transaction,
    execute
):

    first = execute(approved_transaction)

    second = execute(approved_transaction)

    assert first.id == second.id

    assert second.status == TransactionStatus.COMPLETED

    assert read_balances(
        db_session,
        banking_data
    ) == (
        Decimal("95000.00"),
        Decimal("55000.00")
    )

    assert count_execution_audits(
        db_session,
        approved_transaction
    ) == 1


def test_idempotency_replay_after_completion(
    db_session,
    banking_data,
    create_intent,
    execute
):

    transaction_id, request = create_intent()

    execute(transaction_id)

    with db_session.begin():

        replay = TransferIdempotencyService(
            db_session
        ).create_or_get(
            banking_data["customer_id"],
            request
        )

        assert replay.created is False

        assert replay.transaction.id == transaction_id

        assert replay.transaction.status == (
            TransactionStatus.COMPLETED
        )

    assert read_balances(
        db_session,
        banking_data
    ) == (
        Decimal("95000.00"),
        Decimal("55000.00")
    )


# --------------------------------------------------
# State eligibility
# --------------------------------------------------

@pytest.mark.parametrize(
    "status",
    [
        TransactionStatus.PENDING,
        TransactionStatus.PENDING_REVIEW,
        TransactionStatus.REJECTED,
        TransactionStatus.FAILED
    ]
)
def test_non_approved_transaction(
    db_session,
    banking_data,
    create_intent,
    execute,
    status
):

    transaction_id, _ = create_intent(
        status=status
    )

    with pytest.raises(ConflictException):

        execute(transaction_id)

    assert read_status(
        db_session,
        transaction_id
    ) == status

    assert read_balances(
        db_session,
        banking_data
    ) == (
        Decimal("100000.00"),
        Decimal("50000.00")
    )


# --------------------------------------------------
# Authorization
# --------------------------------------------------

def test_foreign_transaction(
    service,
    db_session,
    banking_data,
    approved_transaction
):

    with pytest.raises(NotFoundException):

        service.execute_approved(
            banking_data["recipient_id"],
            approved_transaction
        )

    assert_unchanged(
        db_session,
        banking_data,
        approved_transaction
    )


def test_missing_transaction(execute):

    with pytest.raises(NotFoundException):

        execute(uuid4())


@pytest.mark.parametrize(
    "change",
    ["inactive", "disabled"]
)
def test_unauthorized_customer(
    db_session,
    banking_data,
    approved_transaction,
    execute,
    change
):

    with db_session.begin():

        customer = db_session.get(
            User,
            banking_data["customer_id"]
        )

        if change == "inactive":

            customer.is_active = False

        else:

            customer.password_hash = "!LOGIN_DISABLED"

    with pytest.raises(UnauthorizedException):

        execute(approved_transaction)

    assert_unchanged(
        db_session,
        banking_data,
        approved_transaction
    )


# --------------------------------------------------
# Execution-time validation
# --------------------------------------------------

def test_balance_changed_after_approval(
    db_session,
    banking_data,
    approved_transaction,
    execute
):

    with db_session.begin():

        source = db_session.get(
            Account,
            banking_data["source_id"]
        )

        source.balance = Decimal("100.00")

    with pytest.raises(
        BadRequestException,
        match="Insufficient account balance."
    ):

        execute(approved_transaction)

    assert_unchanged(
        db_session,
        banking_data,
        approved_transaction,
        expected_balances=(
            Decimal("100.00"),
            Decimal("50000.00")
        )
    )


@pytest.mark.parametrize(
    "account_key",
    ["source_id", "destination_id"]
)
def test_account_frozen_after_approval(
    db_session,
    banking_data,
    approved_transaction,
    execute,
    account_key
):

    with db_session.begin():

        account = db_session.get(
            Account,
            banking_data[account_key]
        )

        account.status = AccountStatus.FROZEN.value

    with pytest.raises(BadRequestException):

        execute(approved_transaction)

    assert_unchanged(
        db_session,
        banking_data,
        approved_transaction
    )


def test_beneficiary_deactivated_after_approval(
    db_session,
    banking_data,
    approved_transaction,
    execute
):

    with db_session.begin():

        beneficiary = db_session.get(
            Beneficiary,
            banking_data["beneficiary_id"]
        )

        beneficiary.is_active = False

    with pytest.raises(NotFoundException):

        execute(approved_transaction)

    assert_unchanged(
        db_session,
        banking_data,
        approved_transaction
    )


def test_destination_capacity_changed(
    db_session,
    banking_data,
    approved_transaction,
    execute
):

    with db_session.begin():

        destination = db_session.get(
            Account,
            banking_data["destination_id"]
        )

        destination.balance = MAX_TRANSFER_AMOUNT

    with pytest.raises(
        BadRequestException,
        match="Destination balance capacity exceeded."
    ):

        execute(approved_transaction)

    assert_unchanged(
        db_session,
        banking_data,
        approved_transaction,
        expected_balances=(
            Decimal("100000.00"),
            MAX_TRANSFER_AMOUNT
        )
    )


# --------------------------------------------------
# Atomic rollback protection
# --------------------------------------------------

def test_rollback_on_status_update_failure(
    monkeypatch,
    service,
    db_session,
    banking_data,
    approved_transaction,
    execute
):

    def fail_status_update(*args, **kwargs):

        raise RuntimeError(
            "Simulated status update failure"
        )

    monkeypatch.setattr(
        service.transactions,
        "update_status",
        fail_status_update
    )

    with pytest.raises(
        RuntimeError,
        match="Simulated status update failure"
    ):

        execute(approved_transaction)

    assert_unchanged(
        db_session,
        banking_data,
        approved_transaction
    )


def test_rollback_on_audit_failure(
    monkeypatch,
    service,
    db_session,
    banking_data,
    approved_transaction,
    execute
):

    original_audit = service._record_execution_audit

    def fail_after_audit(*args, **kwargs):

        original_audit(*args, **kwargs)

        raise RuntimeError(
            "Simulated audit failure"
        )

    monkeypatch.setattr(
        service,
        "_record_execution_audit",
        fail_after_audit
    )

    with pytest.raises(
        RuntimeError,
        match="Simulated audit failure"
    ):

        execute(approved_transaction)

    assert_unchanged(
        db_session,
        banking_data,
        approved_transaction
    )


def test_retry_after_rollback(
    monkeypatch,
    service,
    db_session,
    banking_data,
    approved_transaction,
    execute
):

    def fail_audit(*args, **kwargs):

        raise RuntimeError("Temporary failure")

    with monkeypatch.context() as patch:

        patch.setattr(
            service,
            "_record_execution_audit",
            fail_audit
        )

        with pytest.raises(RuntimeError):

            execute(approved_transaction)

    assert_unchanged(
        db_session,
        banking_data,
        approved_transaction
    )

    result = execute(approved_transaction)

    assert result.status == TransactionStatus.COMPLETED

    assert read_balances(
        db_session,
        banking_data
    ) == (
        Decimal("95000.00"),
        Decimal("55000.00")
    )

    assert count_execution_audits(
        db_session,
        approved_transaction
    ) == 1


# --------------------------------------------------
# Transaction boundary
# --------------------------------------------------

def test_execution_requires_clean_session(
    db_session,
    approved_transaction,
    execute
):

    with db_session.begin():

        with pytest.raises(
            RuntimeError,
            match="clean database session"
        ):

            execute(approved_transaction)


# --------------------------------------------------
# Cross-service lock ordering
# --------------------------------------------------

def test_accounts_locked_before_beneficiary(
    monkeypatch,
    service,
    banking_data,
    approved_transaction,
    execute
):

    lock_events = []

    accounts = service.validation.accounts

    beneficiaries = service.validation.beneficiaries

    original_account = accounts.get_by_id

    original_beneficiary = (
        beneficiaries.get_by_id_and_user_id
    )

    def track_account(
        account_id,
        *,
        for_update=False
    ):

        if for_update:

            lock_events.append(
                ("account", account_id)
            )

        return original_account(
            account_id,
            for_update=for_update
        )

    def track_beneficiary(*args, **kwargs):

        if kwargs.get("for_update", False):

            lock_events.append(
                (
                    "beneficiary",
                    kwargs["beneficiary_id"]
                )
            )

        return original_beneficiary(
            *args,
            **kwargs
        )

    monkeypatch.setattr(
        accounts,
        "get_by_id",
        track_account
    )

    monkeypatch.setattr(
        beneficiaries,
        "get_by_id_and_user_id",
        track_beneficiary
    )

    execute(approved_transaction)

    expected_accounts = sorted([
        banking_data["source_id"],
        banking_data["destination_id"]
    ])

    assert lock_events == [
        ("account", expected_accounts[0]),
        ("account", expected_accounts[1]),
        (
            "beneficiary",
            banking_data["beneficiary_id"]
        )
    ]