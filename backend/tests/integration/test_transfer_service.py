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
    AuditLog
)

from app.repositories.transaction_repository import (
    TransactionRepository
)

from app.schemas.transaction import TransferRequest

from app.services.transfer_service import TransferService

from app.services.transfer_idempotency_service import (
    IdempotencyConflictException
)


pytestmark = pytest.mark.integration


# --------------------------------------------------
# Fixtures
# --------------------------------------------------

@pytest.fixture
def service(db_session):

    return TransferService(db_session)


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
def transfer_request(banking_data):

    return TransferRequest(
        source_account_id=banking_data["source_id"],
        beneficiary_id=banking_data["beneficiary_id"],
        amount="5000.00",
        idempotency_key=uuid4(),
        description="Test transfer"
    )


@pytest.fixture
def initiate(service, banking_data, transfer_request):

    def run(*, request_id=None, **changes):

        payload = transfer_request.model_dump()
        payload.update(changes)

        return service.initiate_transfer(
            user_id=banking_data["customer_id"],
            request=TransferRequest(**payload),
            request_id=request_id
        )

    return run


@pytest.fixture
def approved_transaction(db_session, initiate):

    result = initiate()

    transaction_id = result.transaction.id

    # Internal test-only approval.
    # This is not a public approval mechanism.

    with db_session.begin():

        TransactionRepository(
            db_session
        ).update_status(
            transaction_id=transaction_id,
            target_status=TransactionStatus.APPROVED
        )

    return transaction_id


@pytest.fixture
def execute(service, banking_data):

    def run(transaction_id, **kwargs):

        return service._execute_approved_transfer(
            user_id=banking_data["customer_id"],
            transaction_id=transaction_id,
            **kwargs
        )

    return run


# --------------------------------------------------
# Verification helpers
# --------------------------------------------------

def count_transactions(db_session, user_id):

    with db_session.begin():

        return TransactionRepository(
            db_session
        ).count_by_user_id(user_id)


def count_audits(
    db_session,
    transaction_id,
    action
):

    with db_session.begin():

        statement = select(
            func.count(AuditLog.id)
        ).where(
            AuditLog.transaction_id == transaction_id,
            AuditLog.action == action
        )

        return db_session.scalar(statement)


def read_status(db_session, transaction_id):

    with db_session.begin():

        transaction = db_session.get(
            Transaction,
            transaction_id,
            populate_existing=True
        )

        return transaction.status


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


# --------------------------------------------------
# Transfer initiation
# --------------------------------------------------

def test_initiate_transfer(
    db_session,
    banking_data,
    initiate
):

    result = initiate()

    assert result.created is True

    assert result.transaction.status == (
        TransactionStatus.PENDING
    )

    assert result.transaction.amount == (
        Decimal("5000.00")
    )

    assert count_transactions(
        db_session,
        banking_data["customer_id"]
    ) == 1


def test_initiation_preserves_balances(
    db_session,
    banking_data,
    initiate
):

    initiate()

    assert read_balances(
        db_session,
        banking_data
    ) == (
        Decimal("100000.00"),
        Decimal("50000.00")
    )


def test_initiation_audit(
    db_session,
    banking_data,
    initiate
):

    request_id = uuid4()

    result = initiate(request_id=request_id)

    with db_session.begin():

        statement = select(AuditLog).where(
            AuditLog.transaction_id
            == result.transaction.id,

            AuditLog.action
            == "TRANSFER_INITIATED"
        )

        audit = db_session.scalars(
            statement
        ).one()

        assert audit.user_id == (
            banking_data["customer_id"]
        )

        assert audit.request_id == request_id

        assert audit.entity_type == "TRANSACTION"

        assert audit.entity_id == result.transaction.id

        assert audit.event_details == {
            "category": "FUND_TRANSFER",
            "amount": "5000.00",
            "currency": "INR"
        }


# --------------------------------------------------
# Idempotency
# --------------------------------------------------

def test_duplicate_request_no_duplicate_audit(
    db_session,
    banking_data,
    initiate
):

    first = initiate()

    second = initiate()

    assert first.created is True
    assert second.created is False

    assert first.transaction.id == (
        second.transaction.id
    )

    assert count_transactions(
        db_session,
        banking_data["customer_id"]
    ) == 1

    assert count_audits(
        db_session,
        first.transaction.id,
        "TRANSFER_INITIATED"
    ) == 1


def test_conflicting_request(
    db_session,
    banking_data,
    initiate
):

    first = initiate()

    with pytest.raises(
        IdempotencyConflictException
    ):

        initiate(amount="6000.00")

    assert count_transactions(
        db_session,
        banking_data["customer_id"]
    ) == 1

    assert count_audits(
        db_session,
        first.transaction.id,
        "TRANSFER_INITIATED"
    ) == 1


def test_replay_after_beneficiary_deactivation(
    db_session,
    banking_data,
    initiate
):

    first = initiate()

    with db_session.begin():

        beneficiary = db_session.get(
            Beneficiary,
            banking_data["beneficiary_id"]
        )

        beneficiary.is_active = False

    second = initiate()

    assert second.created is False

    assert first.transaction.id == (
        second.transaction.id
    )


# --------------------------------------------------
# Invalid transfer initiation
# --------------------------------------------------

def test_insufficient_balance(
    db_session,
    banking_data,
    initiate
):

    with pytest.raises(BadRequestException):

        initiate(amount="100000.01")

    assert count_transactions(
        db_session,
        banking_data["customer_id"]
    ) == 0


def test_foreign_source_account(
    db_session,
    banking_data,
    initiate
):

    with pytest.raises(NotFoundException):

        initiate(
            source_account_id=banking_data[
                "destination_id"
            ]
        )

    assert count_transactions(
        db_session,
        banking_data["customer_id"]
    ) == 0


def test_inactive_customer(
    db_session,
    banking_data,
    initiate
):

    with db_session.begin():

        customer = db_session.get(
            User,
            banking_data["customer_id"]
        )

        customer.is_active = False

    with pytest.raises(UnauthorizedException):

        initiate()

    assert count_transactions(
        db_session,
        banking_data["customer_id"]
    ) == 0


# --------------------------------------------------
# Initiation rollback
# --------------------------------------------------

def test_initiation_audit_failure_rolls_back(
    monkeypatch,
    service,
    db_session,
    banking_data,
    initiate
):

    original_audit = service._record_audit

    def fail_audit(*args, **kwargs):

        original_audit(*args, **kwargs)

        raise RuntimeError(
            "Simulated initiation audit failure"
        )

    with monkeypatch.context() as patch:

        patch.setattr(
            service,
            "_record_audit",
            fail_audit
        )

        with pytest.raises(RuntimeError):

            initiate()

    assert count_transactions(
        db_session,
        banking_data["customer_id"]
    ) == 0

    # The same request can be retried after rollback.

    result = initiate()

    assert result.created is True

    assert count_audits(
        db_session,
        result.transaction.id,
        "TRANSFER_INITIATED"
    ) == 1


# --------------------------------------------------
# Internal execution
# --------------------------------------------------

def test_internal_approved_execution(
    db_session,
    banking_data,
    approved_transaction,
    execute
):

    result = execute(approved_transaction)

    assert result.status == (
        TransactionStatus.COMPLETED
    )

    assert read_balances(
        db_session,
        banking_data
    ) == (
        Decimal("95000.00"),
        Decimal("55000.00")
    )

    assert count_audits(
        db_session,
        approved_transaction,
        "TRANSFER_COMPLETED"
    ) == 1


def test_pending_transaction_cannot_execute(
    db_session,
    initiate,
    execute
):

    result = initiate()

    with pytest.raises(ConflictException):

        execute(result.transaction.id)

    assert read_status(
        db_session,
        result.transaction.id
    ) == TransactionStatus.PENDING.value


def test_completed_transfer_replay(
    db_session,
    banking_data,
    approved_transaction,
    execute,
    initiate
):

    execute(approved_transaction)

    result = initiate()

    assert result.created is False

    assert result.transaction.id == (
        approved_transaction
    )

    assert result.transaction.status == (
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
# Definitive financial failure handling
# --------------------------------------------------

def test_insufficient_balance_marks_failed(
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

    result = execute(approved_transaction)

    assert result.status == TransactionStatus.FAILED

    with db_session.begin():

        transaction = db_session.get(
            Transaction,
            approved_transaction,
            populate_existing=True
        )

        assert transaction.failure_code == (
            "VALIDATION_FAILED"
        )

    assert read_balances(
        db_session,
        banking_data
    ) == (
        Decimal("100.00"),
        Decimal("50000.00")
    )

    assert count_audits(
        db_session,
        approved_transaction,
        "TRANSFER_FAILED"
    ) == 1


@pytest.mark.parametrize(
    "account_key",
    ["source_id", "destination_id"]
)
def test_frozen_account_marks_failed(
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

    result = execute(approved_transaction)

    assert result.status == TransactionStatus.FAILED

    assert read_balances(
        db_session,
        banking_data
    ) == (
        Decimal("100000.00"),
        Decimal("50000.00")
    )


def test_failure_audit_request_correlation(
    db_session,
    banking_data,
    approved_transaction,
    execute
):

    request_id = uuid4()

    with db_session.begin():

        source = db_session.get(
            Account,
            banking_data["source_id"]
        )

        source.balance = Decimal("0.00")

    execute(
        approved_transaction,
        request_id=request_id
    )

    with db_session.begin():

        statement = select(AuditLog).where(
            AuditLog.transaction_id
            == approved_transaction,

            AuditLog.action
            == "TRANSFER_FAILED"
        )

        audit = db_session.scalars(
            statement
        ).one()

        assert audit.request_id == request_id

        assert audit.event_details[
            "failure_code"
        ] == "VALIDATION_FAILED"


def test_failed_transfer_cannot_execute_again(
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

        source.balance = Decimal("0.00")

    execute(approved_transaction)

    with pytest.raises(ConflictException):

        execute(approved_transaction)

    assert count_audits(
        db_session,
        approved_transaction,
        "TRANSFER_FAILED"
    ) == 1


# --------------------------------------------------
# Unexpected failure protection
# --------------------------------------------------

def test_unexpected_failure_preserves_approved(
    monkeypatch,
    service,
    db_session,
    banking_data,
    approved_transaction,
    execute
):

    def fail_execution(*args, **kwargs):

        raise RuntimeError(
            "Simulated unexpected execution failure"
        )

    monkeypatch.setattr(
        service.execution,
        "execute_approved",
        fail_execution
    )

    with pytest.raises(RuntimeError):

        execute(approved_transaction)

    assert read_status(
        db_session,
        approved_transaction
    ) == TransactionStatus.APPROVED.value

    assert count_audits(
        db_session,
        approved_transaction,
        "TRANSFER_FAILED"
    ) == 0

    assert read_balances(
        db_session,
        banking_data
    ) == (
        Decimal("100000.00"),
        Decimal("50000.00")
    )


def test_failure_audit_rollback(
    monkeypatch,
    service,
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

        source.balance = Decimal("0.00")

    original_audit = service._record_audit

    def fail_audit(*args, **kwargs):

        original_audit(*args, **kwargs)

        raise RuntimeError(
            "Simulated failure audit error"
        )

    monkeypatch.setattr(
        service,
        "_record_audit",
        fail_audit
    )

    with pytest.raises(RuntimeError):

        execute(approved_transaction)

    assert read_status(
        db_session,
        approved_transaction
    ) == TransactionStatus.APPROVED.value

    assert count_audits(
        db_session,
        approved_transaction,
        "TRANSFER_FAILED"
    ) == 0


def test_recovered_validation_not_marked_failed(
    monkeypatch,
    service,
    db_session,
    approved_transaction,
    execute
):

    def temporary_failure(*args, **kwargs):

        raise BadRequestException(
            "Simulated temporary validation failure"
        )

    monkeypatch.setattr(
        service.execution,
        "execute_approved",
        temporary_failure
    )

    # Real validation succeeds during the recheck.

    with pytest.raises(BadRequestException):

        execute(approved_transaction)

    assert read_status(
        db_session,
        approved_transaction
    ) == TransactionStatus.APPROVED.value

    assert count_audits(
        db_session,
        approved_transaction,
        "TRANSFER_FAILED"
    ) == 0


# --------------------------------------------------
# Transaction boundary
# --------------------------------------------------

def test_initiation_requires_clean_session(
    db_session,
    initiate
):

    with db_session.begin():

        with pytest.raises(
            RuntimeError,
            match="clean database session"
        ):

            initiate()
            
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