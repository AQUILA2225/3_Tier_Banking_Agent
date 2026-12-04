from datetime import datetime, timedelta, timezone
from decimal import Decimal
from unittest.mock import patch

import pytest

from sqlalchemy import select

from app.core.exceptions import (
    ConflictException,
    NotFoundException,
)

from app.models import (
    Beneficiary,
    Review,
    TransactionStatus,
    TransferConfirmation,
)

from app.services.transfer_service import TransferService

from app.services.transfer_confirmation_service import (
    TransferConfirmationService,
)

from app.services.transfer_execution_service import (
    TransferExecutionService,
)

from tests.integration.test_concurrent_transfers import (
    banking_data,
    create_session,
    build_request,
    run_concurrently,
    read_balances,
    read_status,
    count_audits,
)


pytestmark = pytest.mark.integration


# --------------------------------------------------
# Fixtures
# --------------------------------------------------

@pytest.fixture
def prepared_banking_data(test_engine, banking_data):

    with create_session(test_engine) as db:

        with db.begin():

            beneficiary = db.get(
                Beneficiary,
                banking_data["beneficiary_id"],
            )

            beneficiary.created_at = (
                datetime.now(timezone.utc)
                - timedelta(days=30)
            )

    return banking_data


# --------------------------------------------------
# Helper functions
# --------------------------------------------------

def initiate_transfer(
    engine,
    data,
    *,
    amount="1000.00",
):

    with create_session(engine) as db:

        result = TransferService(db).initiate_transfer(
            user_id=data["customer_id"],
            request=build_request(
                data,
                amount=amount,
            ),
        )

        return result.transaction


def issue_confirmation(engine, data, transaction_id):

    with create_session(engine) as db:

        return TransferService(db).issue_confirmation(
            user_id=data["customer_id"],
            transaction_id=transaction_id,
        )


def confirm_transfer(
    engine,
    data,
    transaction_id,
    confirmation_id,
):

    with create_session(engine) as db:

        return TransferService(db).confirm_transfer(
            user_id=data["customer_id"],
            transaction_id=transaction_id,
            confirmation_id=confirmation_id,
        )


def read_confirmations(engine, transaction_id):

    with create_session(engine) as db:

        return list(
            db.scalars(
                select(TransferConfirmation)
                .where(
                    TransferConfirmation.transaction_id
                    == transaction_id
                )
                .order_by(
                    TransferConfirmation.issued_at,
                    TransferConfirmation.id,
                )
            ).all()
        )


def assert_single_consumption(engine, transaction_id):

    confirmations = read_confirmations(
        engine,
        transaction_id,
    )

    consumed = [
        confirmation
        for confirmation in confirmations
        if confirmation.consumed_at is not None
    ]

    assert len(consumed) == 1

    evidence = consumed[0]

    assert evidence.confirmed_at is not None

    assert (
        evidence.issued_at
        <= evidence.confirmed_at
        <= evidence.consumed_at
        < evidence.expires_at
    )

    return evidence


# --------------------------------------------------
# Concurrent confirmation issuance
# --------------------------------------------------

def test_concurrent_confirmation_issuance(
    test_engine,
    prepared_banking_data,
):

    data = prepared_banking_data

    transaction = initiate_transfer(
        test_engine,
        data,
    )

    def operation(db):

        return TransferService(db).issue_confirmation(
            user_id=data["customer_id"],
            transaction_id=transaction.id,
        )

    results = run_concurrently(
        test_engine,
        [operation, operation],
    )

    assert len(results) == 2

    assert (
        results[0].confirmation_id
        == results[1].confirmation_id
    )

    confirmations = read_confirmations(
        test_engine,
        transaction.id,
    )

    assert len(confirmations) == 1

    assert confirmations[0].confirmed_at is None
    assert confirmations[0].consumed_at is None


# --------------------------------------------------
# Concurrent expired confirmation replacement
# --------------------------------------------------

def test_concurrent_expired_confirmation_replacement(
    test_engine,
    prepared_banking_data,
):

    data = prepared_banking_data

    transaction = initiate_transfer(
        test_engine,
        data,
    )

    original = issue_confirmation(
        test_engine,
        data,
        transaction.id,
    )

    def operation(db):

        return TransferService(db).issue_confirmation(
            user_id=data["customer_id"],
            transaction_id=transaction.id,
        )

    with patch.object(
        TransferConfirmationService,
        "_now",
        return_value=original.expires_at,
    ):

        results = run_concurrently(
            test_engine,
            [operation, operation],
        )

    assert (
        results[0].confirmation_id
        == results[1].confirmation_id
    )

    assert (
        results[0].confirmation_id
        != original.confirmation_id
    )

    confirmations = read_confirmations(
        test_engine,
        transaction.id,
    )

    assert len(confirmations) == 2

    assert all(
        item.consumed_at is None
        for item in confirmations
    )


# --------------------------------------------------
# Concurrent explicit confirmation
# --------------------------------------------------

@pytest.mark.parametrize(
    "amount,expected_status",
    [
        ("1000.00", TransactionStatus.APPROVED),
        ("90000.00", TransactionStatus.PENDING_REVIEW),
    ],
)
def test_concurrent_confirmation_acceptance(
    test_engine,
    prepared_banking_data,
    amount,
    expected_status,
):

    data = prepared_banking_data

    transaction = initiate_transfer(
        test_engine,
        data,
        amount=amount,
    )

    evidence = issue_confirmation(
        test_engine,
        data,
        transaction.id,
    )

    def operation(db):

        try:

            response = TransferService(db).confirm_transfer(
                user_id=data["customer_id"],
                transaction_id=transaction.id,
                confirmation_id=evidence.confirmation_id,
            )

            return "accepted", response.status

        except ConflictException:

            return "conflict", None

    results = run_concurrently(
        test_engine,
        [operation, operation],
    )

    outcomes = [
        outcome
        for outcome, _ in results
    ]

    assert outcomes.count("accepted") == 1
    assert outcomes.count("conflict") == 1

    accepted_status = next(
        status
        for outcome, status in results
        if outcome == "accepted"
    )

    assert accepted_status == expected_status

    assert read_status(
        test_engine,
        transaction.id,
    ) == expected_status.value

    consumed = assert_single_consumption(
        test_engine,
        transaction.id,
    )

    assert consumed.id == evidence.confirmation_id

    assert count_audits(
        test_engine,
        transaction.id,
        "TRANSFER_CONFIRMATION_ACCEPTED",
    ) == 1

    assert read_balances(
        test_engine,
        data,
    ) == (
        Decimal("100000.00"),
        Decimal("100000.00"),
    )

    with create_session(test_engine) as db:

        reviews = db.scalars(
            select(Review).where(
                Review.transaction_id == transaction.id
            )
        ).all()

        if expected_status == TransactionStatus.PENDING_REVIEW:

            assert len(reviews) == 1
            assert reviews[0].status == "PENDING"
            assert reviews[0].reviewer_id is None

        else:

            assert len(reviews) == 0


# --------------------------------------------------
# Concurrent authorized and unauthorized confirmation
# --------------------------------------------------

def test_concurrent_foreign_customer_confirmation(
    test_engine,
    prepared_banking_data,
):

    data = prepared_banking_data

    transaction = initiate_transfer(
        test_engine,
        data,
    )

    evidence = issue_confirmation(
        test_engine,
        data,
        transaction.id,
    )

    def owner_operation(db):

        response = TransferService(db).confirm_transfer(
            user_id=data["customer_id"],
            transaction_id=transaction.id,
            confirmation_id=evidence.confirmation_id,
        )

        return response.status

    def foreign_operation(db):

        try:

            TransferService(db).confirm_transfer(
                user_id=data["recipient_id"],
                transaction_id=transaction.id,
                confirmation_id=evidence.confirmation_id,
            )

        except NotFoundException:

            return "not_found"

        pytest.fail(
            "Foreign customer confirmation was accepted."
        )

    results = run_concurrently(
        test_engine,
        [owner_operation, foreign_operation],
    )

    assert results == [
        TransactionStatus.APPROVED,
        "not_found",
    ]

    assert_single_consumption(
        test_engine,
        transaction.id,
    )

    assert count_audits(
        test_engine,
        transaction.id,
        "TRANSFER_CONFIRMATION_ACCEPTED",
    ) == 1


# --------------------------------------------------
# Concurrent confirmation and execution
# --------------------------------------------------

def test_concurrent_confirmation_and_execution(
    test_engine,
    prepared_banking_data,
):

    data = prepared_banking_data

    transaction = initiate_transfer(
        test_engine,
        data,
    )

    evidence = issue_confirmation(
        test_engine,
        data,
        transaction.id,
    )

    def confirmation_operation(db):

        response = TransferService(db).confirm_transfer(
            user_id=data["customer_id"],
            transaction_id=transaction.id,
            confirmation_id=evidence.confirmation_id,
        )

        return response.status

    def execution_operation(db):

        try:

            response = TransferExecutionService(
                db
            ).execute_approved(
                user_id=data["customer_id"],
                transaction_id=transaction.id,
            )

            return response.status

        except ConflictException:

            return "conflict"

    results = run_concurrently(
        test_engine,
        [
            confirmation_operation,
            execution_operation,
        ],
    )

    assert results[0] == TransactionStatus.APPROVED

    assert results[1] in (
        TransactionStatus.COMPLETED,
        "conflict",
    )

    assert_single_consumption(
        test_engine,
        transaction.id,
    )

    if results[1] == "conflict":

        assert read_balances(
            test_engine,
            data,
        ) == (
            Decimal("100000.00"),
            Decimal("100000.00"),
        )

    # Retry through the internal execution service.
    # Execution must be safe regardless of which
    # concurrent request acquired the lock first.

    with create_session(test_engine) as db:

        response = TransferExecutionService(
            db
        ).execute_approved(
            user_id=data["customer_id"],
            transaction_id=transaction.id,
        )

    assert response.status == TransactionStatus.COMPLETED

    assert read_balances(
        test_engine,
        data,
    ) == (
        Decimal("99000.00"),
        Decimal("101000.00"),
    )

    assert count_audits(
        test_engine,
        transaction.id,
        "TRANSFER_COMPLETED",
    ) == 1


# --------------------------------------------------
# Concurrent execution after genuine customer consent
# --------------------------------------------------

def test_concurrent_execution_after_customer_confirmation(
    test_engine,
    prepared_banking_data,
):

    data = prepared_banking_data

    transaction = initiate_transfer(
        test_engine,
        data,
    )

    evidence = issue_confirmation(
        test_engine,
        data,
        transaction.id,
    )

    approved = confirm_transfer(
        test_engine,
        data,
        transaction.id,
        evidence.confirmation_id,
    )

    assert approved.status == TransactionStatus.APPROVED

    def operation(db):

        return TransferExecutionService(
            db
        ).execute_approved(
            user_id=data["customer_id"],
            transaction_id=transaction.id,
        )

    results = run_concurrently(
        test_engine,
        [operation, operation],
    )

    assert all(
        result.status == TransactionStatus.COMPLETED
        for result in results
    )

    assert read_balances(
        test_engine,
        data,
    ) == (
        Decimal("99000.00"),
        Decimal("101000.00"),
    )

    assert_single_consumption(
        test_engine,
        transaction.id,
    )

    assert count_audits(
        test_engine,
        transaction.id,
        "TRANSFER_CONFIRMATION_ACCEPTED",
    ) == 1

    assert count_audits(
        test_engine,
        transaction.id,
        "TRANSFER_COMPLETED",
    ) == 1


# --------------------------------------------------
# Concurrent replay after completed execution
# --------------------------------------------------

def test_concurrent_confirmation_replay_after_execution(
    test_engine,
    prepared_banking_data,
):

    data = prepared_banking_data

    transaction = initiate_transfer(
        test_engine,
        data,
    )

    evidence = issue_confirmation(
        test_engine,
        data,
        transaction.id,
    )

    confirm_transfer(
        test_engine,
        data,
        transaction.id,
        evidence.confirmation_id,
    )

    with create_session(test_engine) as db:

        TransferExecutionService(db).execute_approved(
            user_id=data["customer_id"],
            transaction_id=transaction.id,
        )

    def operation(db):

        try:

            TransferService(db).confirm_transfer(
                user_id=data["customer_id"],
                transaction_id=transaction.id,
                confirmation_id=evidence.confirmation_id,
            )

        except ConflictException:

            return "conflict"

        pytest.fail("Confirmation replay was accepted.")

    results = run_concurrently(
        test_engine,
        [operation, operation],
    )

    assert results == ["conflict", "conflict"]

    assert_single_consumption(
        test_engine,
        transaction.id,
    )

    assert read_balances(
        test_engine,
        data,
    ) == (
        Decimal("99000.00"),
        Decimal("101000.00"),
    )

    assert count_audits(
        test_engine,
        transaction.id,
        "TRANSFER_COMPLETED",
    ) == 1

    assert count_audits(
        test_engine,
        transaction.id,
        "TRANSFER_CONFIRMATION_ACCEPTED",
    ) == 1