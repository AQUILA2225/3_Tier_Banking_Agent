from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from threading import Barrier
from uuid import uuid4

import pytest

from sqlalchemy import delete, func, select, text
from sqlalchemy.orm import Session

from app.core.exceptions import ConflictException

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
    Review,
    FraudAssessment,
    TransferConfirmation
)

from app.repositories.transaction_repository import (
    TransactionRepository
)
from app.schemas.transaction import TransferRequest
from app.services.transfer_service import TransferService
from tests.integration.approval_helpers import approve_for_test

pytestmark = pytest.mark.integration


# --------------------------------------------------
# Independent database sessions
# --------------------------------------------------

def create_session(engine):

    return Session(
        bind=engine,
        autoflush=False,
        expire_on_commit=False
    )


# --------------------------------------------------
# Committed test data
# --------------------------------------------------

@pytest.fixture
def banking_data(test_engine):

    user_ids = []
    account_ids = []
    beneficiary_ids = []

    # Prevent committed test data from entering
    # the development or production database.

    with test_engine.connect() as connection:

        database, username = connection.execute(
            text(
                "SELECT current_database(), current_user"
            )
        ).one()

        if (
            database != "banking_agent_test_db"
            or username != "banking_test_app"
        ):

            raise RuntimeError(
                "Concurrency tests require the "
                "isolated banking test database."
            )

    try:

        with create_session(test_engine) as db:

            with db.begin():

                def create_user():

                    user = User(
                        full_name="Concurrency Test Customer",
                        email=f"{uuid4().hex}@example.com",
                        password_hash="test-only-password-hash",
                        role=UserRole.CUSTOMER.value,
                        is_active=True
                    )

                    db.add(user)
                    db.flush()

                    user_ids.append(user.id)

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

                    db.add(account)
                    db.flush()

                    account_ids.append(account.id)

                    return account

                source = create_account(
                    customer, "001"
                )

                destination = create_account(
                    recipient, "002"
                )

                def create_beneficiary(user, account):

                    beneficiary = Beneficiary(
                        user_id=user.id,
                        account_id=account.id,
                        nickname="Concurrency recipient",
                        is_active=True
                    )

                    db.add(beneficiary)
                    db.flush()

                    beneficiary_ids.append(
                        beneficiary.id
                    )

                    return beneficiary

                beneficiary = create_beneficiary(
                    customer,
                    destination
                )

                reverse_beneficiary = (
                    create_beneficiary(
                        recipient,
                        source
                    )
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

        # Data is committed and visible to all
        # independent PostgreSQL connections.

        yield data

    finally:

        # Delete only records created by this test.
        # Never truncate shared database tables.

        if user_ids:

            with create_session(test_engine) as db:

                with db.begin():

                    transaction_ids = select(
                        Transaction.id
                    ).where(
                        Transaction.initiated_by.in_(
                            user_ids
                        )
                    )

                    db.execute(
                        delete(AuditLog).where(
                            AuditLog.transaction_id.in_(
                                transaction_ids
                            )
                        )
                    )

                    db.execute(
                        delete(AuditLog).where(
                            AuditLog.user_id.in_(
                                user_ids
                            )
                        )
                    )
                    reviewer_ids = db.scalars(
                        select(Review.reviewer_id).where(
                            Review.transaction_id.in_(transaction_ids),
                            Review.reviewer_id.is_not(None)
                        )
                    ).all()

                    db.execute(
                        delete(Review).where(
                            Review.transaction_id.in_(
                                transaction_ids
                            )
                        )
                    )
                    if reviewer_ids:
                        db.execute(
                            delete(User).where(
                                User.id.in_(reviewer_ids),
                                User.role == UserRole.REVIEWER.value
                            )
                    )

                    db.execute(
                        delete(FraudAssessment).where(
                            FraudAssessment.transaction_id.in_(
                                transaction_ids
                            )
                        )
                    )

                    # Delete dependent transfer confirmation records.
                    db.execute(
                        delete(TransferConfirmation).where(
                            TransferConfirmation.transaction_id.in_(
                                transaction_ids
                            )
                        )
                    )

                    db.execute(
                        delete(Transaction).where(
                            Transaction.initiated_by.in_(
                                user_ids
                            )
                        )
                    )

                    db.execute(
                        delete(Beneficiary).where(
                            Beneficiary.id.in_(
                                beneficiary_ids
                            )
                        )
                    )

                    db.execute(
                        delete(Account).where(
                            Account.id.in_(
                                account_ids
                            )
                        )
                    )

                    db.execute(
                        delete(User).where(
                            User.id.in_(user_ids)
                        )
                    )


# --------------------------------------------------
# Transfer request factory
# --------------------------------------------------

def build_request(
    banking_data,
    *,
    amount="5000.00",
    idempotency_key=None,
    reverse=False
):

    if reverse:

        source_id = banking_data["destination_id"]

        beneficiary_id = banking_data[
            "reverse_beneficiary_id"
        ]

    else:

        source_id = banking_data["source_id"]

        beneficiary_id = banking_data[
            "beneficiary_id"
        ]

    return TransferRequest(
        source_account_id=source_id,
        beneficiary_id=beneficiary_id,
        amount=amount,
        idempotency_key=(
            idempotency_key
            if idempotency_key is not None
            else uuid4()
        ),
        description="Concurrency test transfer"
    )


# --------------------------------------------------
# Concurrent worker runner
# --------------------------------------------------

def run_concurrently(engine, operations):

    barrier = Barrier(
        len(operations),
        timeout=15
    )

    def worker(operation):

        with engine.connect() as connection:

            # Bound database lock and statement waits.

            connection.execute(
                text("SET lock_timeout = '10s'")
            )

            connection.execute(
                text("SET statement_timeout = '20s'")
            )

            backend_pid = connection.scalar(
                text("SELECT pg_backend_pid()")
            )

            connection.commit()

            try:

                with Session(
                    bind=connection,
                    autoflush=False,
                    expire_on_commit=False
                ) as db:

                    # All workers reach this point
                    # before operations begin.

                    barrier.wait()

                    result = operation(db)

                    return backend_pid, result

            finally:

                if connection.in_transaction():

                    connection.rollback()

                connection.execute(
                    text("RESET lock_timeout")
                )

                connection.execute(
                    text("RESET statement_timeout")
                )

                connection.commit()

    with ThreadPoolExecutor(
        max_workers=len(operations)
    ) as executor:

        futures = [
            executor.submit(worker, operation)
            for operation in operations
        ]

        results = [
            future.result(timeout=45)
            for future in futures
        ]

    # Prove that workers used different PostgreSQL
    # backend connections.

    backend_pids = {
        backend_pid
        for backend_pid, _ in results
    }

    assert len(backend_pids) == len(operations)

    return [
        result
        for _, result in results
    ]


# --------------------------------------------------
# Internal test-only transaction approval
# --------------------------------------------------

def create_approved_transaction(
    engine,
    banking_data,
    *,
    amount="5000.00",
    reverse=False
):

    user_id = banking_data[
        "recipient_id" if reverse else "customer_id"
    ]

    request = build_request(
        banking_data,
        amount=amount,
        reverse=reverse
    )

    with create_session(engine) as db:

        result = TransferService(
            db
        ).initiate_transfer(
            user_id=user_id,
            request=request
        )

        transaction_id = result.transaction.id

        with db.begin():
            approve_for_test(db, transaction_id)
    return transaction_id

# --------------------------------------------------
# Verification helpers
# --------------------------------------------------

def read_balances(engine, banking_data):

    with create_session(engine) as db:

        source = db.get(
            Account,
            banking_data["source_id"]
        )

        destination = db.get(
            Account,
            banking_data["destination_id"]
        )

        return source.balance, destination.balance


def read_status(engine, transaction_id):

    with create_session(engine) as db:

        transaction = db.get(
            Transaction,
            transaction_id
        )

        return transaction.status


def count_transactions(engine, user_id):

    with create_session(engine) as db:

        return TransactionRepository(
            db
        ).count_by_user_id(user_id)


def count_audits(engine, transaction_id, action):

    with create_session(engine) as db:

        statement = select(
            func.count(AuditLog.id)
        ).where(
            AuditLog.transaction_id == transaction_id,
            AuditLog.action == action
        )

        return db.scalar(statement)


def assert_total_balance_preserved(
    engine,
    banking_data
):

    balances = read_balances(
        engine,
        banking_data
    )

    assert sum(balances) == Decimal("200000.00")

    assert all(
        balance >= Decimal("0.00")
        for balance in balances
    )


# --------------------------------------------------
# Test 1: Concurrent identical requests
# --------------------------------------------------

def test_concurrent_identical_requests(
    test_engine,
    banking_data
):

    user_id = banking_data["customer_id"]

    request = build_request(banking_data)

    def initiate(db):

        return TransferService(
            db
        ).initiate_transfer(
            user_id=user_id,
            request=request
        )

    first, second = run_concurrently(
        test_engine,
        [initiate, initiate]
    )

    assert first.transaction.id == (
        second.transaction.id
    )

    assert sorted([
        first.created,
        second.created
    ]) == [False, True]

    assert count_transactions(
        test_engine,
        user_id
    ) == 1

    assert count_audits(
        test_engine,
        first.transaction.id,
        "TRANSFER_INITIATED"
    ) == 1

    assert read_balances(
        test_engine,
        banking_data
    ) == (
        Decimal("100000.00"),
        Decimal("100000.00")
    )


# --------------------------------------------------
# Test 2: Conflicting idempotency requests
# --------------------------------------------------

def test_concurrent_conflicting_requests(
    test_engine,
    banking_data
):

    user_id = banking_data["customer_id"]

    key = uuid4()

    first_request = build_request(
        banking_data,
        amount="5000.00",
        idempotency_key=key
    )

    second_request = build_request(
        banking_data,
        amount="6000.00",
        idempotency_key=key
    )

    def operation(request):

        def initiate(db):

            try:

                result = TransferService(
                    db
                ).initiate_transfer(
                    user_id=user_id,
                    request=request
                )

                return "created", result

            except ConflictException:

                return "conflict", None

        return initiate

    results = run_concurrently(
        test_engine,
        [
            operation(first_request),
            operation(second_request)
        ]
    )

    assert sorted([
        outcome
        for outcome, _ in results
    ]) == ["conflict", "created"]

    assert count_transactions(
        test_engine,
        user_id
    ) == 1

    successful = next(
        result
        for outcome, result in results
        if outcome == "created"
    )

    assert successful.created is True

    assert count_audits(
        test_engine,
        successful.transaction.id,
        "TRANSFER_INITIATED"
    ) == 1


# --------------------------------------------------
# Test 3: Concurrent execution of one transaction
# --------------------------------------------------

def test_concurrent_duplicate_execution(
    test_engine,
    banking_data
):

    user_id = banking_data["customer_id"]

    transaction_id = create_approved_transaction(
        test_engine,
        banking_data
    )

    def execute(db):

        return TransferService(
            db
        )._execute_approved_transfer(
            user_id=user_id,
            transaction_id=transaction_id
        )

    first, second = run_concurrently(
        test_engine,
        [execute, execute]
    )

    assert first.status == TransactionStatus.COMPLETED

    assert second.status == TransactionStatus.COMPLETED

    assert first.id == second.id == transaction_id

    assert read_balances(
        test_engine,
        banking_data
    ) == (
        Decimal("95000.00"),
        Decimal("105000.00")
    )

    assert count_audits(
        test_engine,
        transaction_id,
        "TRANSFER_COMPLETED"
    ) == 1

    assert_total_balance_preserved(
        test_engine,
        banking_data
    )


# --------------------------------------------------
# Test 4: Concurrent insufficient balance
# --------------------------------------------------

def test_concurrent_insufficient_balance(
    test_engine,
    banking_data
):

    user_id = banking_data["customer_id"]

    first_id = create_approved_transaction(
        test_engine,
        banking_data,
        amount="70000.00"
    )

    second_id = create_approved_transaction(
        test_engine,
        banking_data,
        amount="70000.00"
    )

    def operation(transaction_id):

        def execute(db):

            return TransferService(
                db
            )._execute_approved_transfer(
                user_id=user_id,
                transaction_id=transaction_id
            )

        return execute

    results = run_concurrently(
        test_engine,
        [
            operation(first_id),
            operation(second_id)
        ]
    )

    assert sorted([
        result.status.value
        for result in results
    ]) == ["COMPLETED", "FAILED"]

    assert read_balances(
        test_engine,
        banking_data
    ) == (
        Decimal("30000.00"),
        Decimal("170000.00")
    )

    for result in results:

        action = (
            "TRANSFER_COMPLETED"
            if result.status == TransactionStatus.COMPLETED
            else "TRANSFER_FAILED"
        )

        assert count_audits(
            test_engine,
            result.id,
            action
        ) == 1

        assert read_status(
            test_engine,
            result.id
        ) == result.status.value

    assert_total_balance_preserved(
        test_engine,
        banking_data
    )


# --------------------------------------------------
# Test 5: Concurrent valid transfers
# --------------------------------------------------

def test_concurrent_valid_transfers(
    test_engine,
    banking_data
):

    user_id = banking_data["customer_id"]

    first_id = create_approved_transaction(
        test_engine,
        banking_data,
        amount="20000.00"
    )

    second_id = create_approved_transaction(
        test_engine,
        banking_data,
        amount="30000.00"
    )

    def operation(transaction_id):

        def execute(db):

            return TransferService(
                db
            )._execute_approved_transfer(
                user_id=user_id,
                transaction_id=transaction_id
            )

        return execute

    results = run_concurrently(
        test_engine,
        [
            operation(first_id),
            operation(second_id)
        ]
    )

    assert all(
        result.status == TransactionStatus.COMPLETED
        for result in results
    )

    assert read_balances(
        test_engine,
        banking_data
    ) == (
        Decimal("50000.00"),
        Decimal("150000.00")
    )

    for transaction_id in (first_id, second_id):

        assert count_audits(
            test_engine,
            transaction_id,
            "TRANSFER_COMPLETED"
        ) == 1

    assert_total_balance_preserved(
        test_engine,
        banking_data
    )


# --------------------------------------------------
# Test 6: Opposite-direction transfers
# --------------------------------------------------

def test_concurrent_opposite_transfers(
    test_engine,
    banking_data
):

    first_id = create_approved_transaction(
        test_engine,
        banking_data,
        amount="10000.00"
    )

    second_id = create_approved_transaction(
        test_engine,
        banking_data,
        amount="4000.00",
        reverse=True
    )

    def forward(db):

        return TransferService(
            db
        )._execute_approved_transfer(
            user_id=banking_data["customer_id"],
            transaction_id=first_id
        )

    def reverse(db):

        return TransferService(
            db
        )._execute_approved_transfer(
            user_id=banking_data["recipient_id"],
            transaction_id=second_id
        )

    results = run_concurrently(
        test_engine,
        [forward, reverse]
    )

    assert all(
        result.status == TransactionStatus.COMPLETED
        for result in results
    )

    assert read_balances(
        test_engine,
        banking_data
    ) == (
        Decimal("94000.00"),
        Decimal("106000.00")
    )

    assert_total_balance_preserved(
        test_engine,
        banking_data
    )


# --------------------------------------------------
# Test 7: Real transaction rollback
# --------------------------------------------------

def test_committed_execution_rollback(
    test_engine,
    banking_data,
    monkeypatch
):

    transaction_id = create_approved_transaction(
        test_engine,
        banking_data
    )

    with create_session(test_engine) as db:

        service = TransferService(db)

        original_audit = (
            service.execution._record_execution_audit
        )

        def fail_audit(*args, **kwargs):

            original_audit(*args, **kwargs)

            raise RuntimeError(
                "Simulated execution audit failure"
            )

        monkeypatch.setattr(
            service.execution,
            "_record_execution_audit",
            fail_audit
        )

        with pytest.raises(
            RuntimeError,
            match="Simulated execution audit failure"
        ):

            service._execute_approved_transfer(
                user_id=banking_data["customer_id"],
                transaction_id=transaction_id
            )

    # Verify rollback through a new database session.

    assert read_status(
        test_engine,
        transaction_id
    ) == TransactionStatus.APPROVED.value

    assert read_balances(
        test_engine,
        banking_data
    ) == (
        Decimal("100000.00"),
        Decimal("100000.00")
    )

    assert count_audits(
        test_engine,
        transaction_id,
        "TRANSFER_COMPLETED"
    ) == 0

    assert_total_balance_preserved(
        test_engine,
        banking_data
    )


# --------------------------------------------------
# Test 8: Concurrent retry after confirmed rollback
# --------------------------------------------------

def test_concurrent_retry_after_rollback(
    test_engine,
    banking_data,
    monkeypatch
):

    user_id = banking_data["customer_id"]

    transaction_id = create_approved_transaction(
        test_engine,
        banking_data
    )

    with create_session(test_engine) as db:

        service = TransferService(db)

        original_audit = (
            service.execution._record_execution_audit
        )

        def fail_audit(*args, **kwargs):

            original_audit(*args, **kwargs)

            raise RuntimeError(
                "Simulated rollback before retry"
            )

        with monkeypatch.context() as patch:

            patch.setattr(
                service.execution,
                "_record_execution_audit",
                fail_audit
            )

            with pytest.raises(RuntimeError):

                service._execute_approved_transfer(
                    user_id=user_id,
                    transaction_id=transaction_id
                )

    assert read_status(
        test_engine,
        transaction_id
    ) == TransactionStatus.APPROVED.value

    def retry(db):

        return TransferService(
            db
        )._execute_approved_transfer(
            user_id=user_id,
            transaction_id=transaction_id
        )

    results = run_concurrently(
        test_engine,
        [retry, retry]
    )

    assert all(
        result.status == TransactionStatus.COMPLETED
        for result in results
    )

    assert read_balances(
        test_engine,
        banking_data
    ) == (
        Decimal("95000.00"),
        Decimal("105000.00")
    )

    assert count_audits(
        test_engine,
        transaction_id,
        "TRANSFER_COMPLETED"
    ) == 1

    assert_total_balance_preserved(
        test_engine,
        banking_data
    )
    
def test_concurrent_fraud_assessment_creation(
    test_engine,
    banking_data
):

    from app.services.fraud_assessment_service import (
        FraudAssessmentService
    )

    from app.services.transfer_idempotency_service import (
        TransferIdempotencyService
    )

    user_id = banking_data["customer_id"]

    request = build_request(banking_data)

    with create_session(test_engine) as db:

        with db.begin():

            result = TransferIdempotencyService(
                db
            ).create_or_get(
                user_id=user_id,
                request=request
            )

            transaction_id = result.transaction.id

    def assess(db):

        return FraudAssessmentService(db).assess(
            user_id=user_id,
            transaction_id=transaction_id
        )

    first, second = run_concurrently(
        test_engine,
        [assess, assess]
    )

    assert first.assessment.id == second.assessment.id

    assert sorted([
        first.created,
        second.created
    ]) == [False, True]

    with create_session(test_engine) as db:

        assessment_count = db.scalar(
            select(func.count(FraudAssessment.id)).where(
                FraudAssessment.transaction_id
                == transaction_id
            )
        )

        assert assessment_count == 1

    assert count_audits(
        test_engine,
        transaction_id,
        "FRAUD_ASSESSMENT_CREATED"
    ) == 1

    assert read_balances(
        test_engine,
        banking_data
    ) == (
        Decimal("100000.00"),
        Decimal("100000.00")
    )