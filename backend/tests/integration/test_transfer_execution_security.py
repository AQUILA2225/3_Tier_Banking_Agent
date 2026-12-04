from datetime import datetime, timedelta, timezone
from decimal import Decimal
from unittest.mock import patch
from uuid import uuid4

import pytest

from sqlalchemy import select

from app.core.exceptions import ConflictException

from app.models import (
    Account,
    AuditLog,
    Transaction,
    TransactionStatus,
    TransferConfirmation,
)

from app.services.transfer_execution_service import (
    TransferExecutionService,
)

from app.services.transfer_confirmation_service import (
    TransferConfirmationService,
)

from tests.integration.approval_helpers import (
    approve_for_test,
)

from tests.integration.test_transfer_confirmation_workflow import (
    prepared_transfer,
    transfer,
    service,
    initiate,
    issue,
    confirm,
)


pytestmark = pytest.mark.integration


@pytest.fixture
def execution(db_session):

    return TransferExecutionService(db_session)


@pytest.fixture
def approved_transfer(
    db_session,
    service,
    prepared_transfer,
):

    result = initiate(
        service,
        prepared_transfer,
        amount=Decimal("1000.00"),
    )

    evidence = issue(
        service,
        prepared_transfer,
        result.transaction.id,
    )

    response = confirm(
        service,
        prepared_transfer,
        result.transaction.id,
        evidence.confirmation_id,
    )

    assert response.status == TransactionStatus.APPROVED

    return (
        prepared_transfer,
        result.transaction.id,
        evidence.confirmation_id,
    )


def execute(execution, approved):

    transfer, transaction_id, _ = approved

    return execution.execute_approved(
        user_id=transfer.customer_id,
        transaction_id=transaction_id,
    )


def assert_unchanged_balances(
    db_session,
    transfer,
):

    with db_session.begin():

        source = db_session.get(
            Account,
            transfer.source_account_id,
        )

        destination = db_session.get(
            Account,
            transfer.destination_account_id,
        )

        assert source.balance == Decimal("100000.00")

        assert destination.balance == Decimal("10000.00")


# --------------------------------------------------
# Successful execution
# --------------------------------------------------


def test_execute_with_consumed_confirmation(
    db_session,
    execution,
    approved_transfer,
):

    response = execute(
        execution,
        approved_transfer,
    )

    assert response.status == TransactionStatus.COMPLETED

    transfer, _, confirmation_id = approved_transfer

    with db_session.begin():

        source = db_session.get(
            Account,
            transfer.source_account_id,
        )

        destination = db_session.get(
            Account,
            transfer.destination_account_id,
        )

        confirmation = db_session.get(
            TransferConfirmation,
            confirmation_id,
        )

        assert source.balance == Decimal("99000.00")

        assert destination.balance == Decimal("11000.00")

        assert confirmation.consumed_at is not None


# --------------------------------------------------
# Missing confirmation protection
# --------------------------------------------------


def test_approved_without_confirmation_blocked(
    db_session,
    execution,
    approved_transfer,
):

    transfer, _, confirmation_id = approved_transfer

    with db_session.begin():

        confirmation = db_session.get(
            TransferConfirmation,
            confirmation_id,
        )

        db_session.delete(confirmation)

    with pytest.raises(ConflictException):

        execute(execution, approved_transfer)

    assert_unchanged_balances(
        db_session,
        transfer,
    )


def test_unconsumed_confirmation_blocked(
    db_session,
    execution,
    approved_transfer,
):

    transfer, _, confirmation_id = approved_transfer

    with db_session.begin():

        confirmation = db_session.get(
            TransferConfirmation,
            confirmation_id,
        )

        confirmation.consumed_at = None

    with pytest.raises(ConflictException):

        execute(execution, approved_transfer)

    assert_unchanged_balances(
        db_session,
        transfer,
    )


def test_unconfirmed_evidence_blocked(
    db_session,
    execution,
    approved_transfer,
):

    transfer, _, confirmation_id = approved_transfer

    with db_session.begin():

        confirmation = db_session.get(
            TransferConfirmation,
            confirmation_id,
        )

        confirmation.consumed_at = None
        confirmation.confirmed_at = None

    with pytest.raises(ConflictException):

        execute(execution, approved_transfer)

    assert_unchanged_balances(
        db_session,
        transfer,
    )


# --------------------------------------------------
# Snapshot tampering protection
# --------------------------------------------------


@pytest.mark.parametrize(
    "field,value",
    [
        ("amount", Decimal("2000.00")),
        ("description", "Unauthorized modification"),
    ],
)
def test_modified_transaction_blocked(
    db_session,
    execution,
    approved_transfer,
    field,
    value,
):

    transfer, transaction_id, _ = approved_transfer

    with db_session.begin():

        transaction = db_session.get(
            Transaction,
            transaction_id,
        )

        setattr(transaction, field, value)

    with pytest.raises(ConflictException):

        execute(execution, approved_transfer)

    assert_unchanged_balances(
        db_session,
        transfer,
    )


def test_modified_confirmation_snapshot_blocked(
    db_session,
    execution,
    approved_transfer,
):

    transfer, _, confirmation_id = approved_transfer

    with db_session.begin():

        confirmation = db_session.get(
            TransferConfirmation,
            confirmation_id,
        )

        confirmation.amount = Decimal("2000.00")

    with pytest.raises(ConflictException):

        execute(execution, approved_transfer)

    assert_unchanged_balances(
        db_session,
        transfer,
    )


# --------------------------------------------------
# Durable consent verification
# --------------------------------------------------


def test_consumed_confirmation_survives_expiration(
    db_session,
    execution,
    approved_transfer,
):

    _, _, confirmation_id = approved_transfer

    with db_session.begin():

        confirmation = db_session.get(
            TransferConfirmation,
            confirmation_id,
        )

        later = (
            confirmation.expires_at
            + timedelta(hours=2)
        ).astimezone(timezone.utc)

    with patch.object(
        TransferConfirmationService,
        "_now",
        return_value=later,
    ):

        response = execute(
            execution,
            approved_transfer,
        )

    assert response.status == TransactionStatus.COMPLETED


def test_future_confirmation_timestamp_blocked(
    db_session,
    execution,
    approved_transfer,
):

    transfer, _, confirmation_id = approved_transfer

    future = (
        datetime.now(timezone.utc)
        + timedelta(hours=1)
    )

    with db_session.begin():

        confirmation = db_session.get(
            TransferConfirmation,
            confirmation_id,
        )

        confirmation.issued_at = future

        confirmation.confirmed_at = (
            future + timedelta(seconds=10)
        )

        confirmation.consumed_at = (
            future + timedelta(seconds=20)
        )

        confirmation.expires_at = (
            future + timedelta(seconds=300)
        )

    with pytest.raises(ConflictException):

        execute(execution, approved_transfer)

    assert_unchanged_balances(
        db_session,
        transfer,
    )


# --------------------------------------------------
# Fraud protection remains mandatory
# --------------------------------------------------


def test_human_review_cannot_be_bypassed(
    db_session,
    service,
    execution,
    prepared_transfer,
):

    result = initiate(
        service,
        prepared_transfer,
        amount=Decimal("90000.00"),
    )

    evidence = issue(
        service,
        prepared_transfer,
        result.transaction.id,
    )

    response = confirm(
        service,
        prepared_transfer,
        result.transaction.id,
        evidence.confirmation_id,
    )

    assert response.status == (
        TransactionStatus.PENDING_REVIEW
    )

    # Simulate an unauthorized status modification.

    with db_session.begin():

        transaction = db_session.get(
            Transaction,
            result.transaction.id,
        )

        transaction.status = (
            TransactionStatus.APPROVED.value
        )

    with pytest.raises(ConflictException):

        execution.execute_approved(
            user_id=prepared_transfer.customer_id,
            transaction_id=result.transaction.id,
        )

    assert_unchanged_balances(
        db_session,
        prepared_transfer,
    )


def test_approved_human_review_with_durable_consent(
    db_session,
    service,
    execution,
    prepared_transfer,
):

    result = initiate(
        service,
        prepared_transfer,
        amount=Decimal("90000.00"),
    )

    evidence = issue(
        service,
        prepared_transfer,
        result.transaction.id,
    )

    confirm(
        service,
        prepared_transfer,
        result.transaction.id,
        evidence.confirmation_id,
    )

    with db_session.begin():

        approve_for_test(
            db_session,
            result.transaction.id,
        )

        confirmation = db_session.get(
            TransferConfirmation,
            evidence.confirmation_id,
        )

        later = (
            confirmation.expires_at
            + timedelta(hours=2)
        ).astimezone(timezone.utc)

    with patch.object(
        TransferConfirmationService,
        "_now",
        return_value=later,
    ):

        response = execution.execute_approved(
            user_id=prepared_transfer.customer_id,
            transaction_id=result.transaction.id,
        )

    assert response.status == TransactionStatus.COMPLETED


# --------------------------------------------------
# Idempotency protection
# --------------------------------------------------


def test_execution_replay_does_not_move_funds_twice(
    db_session,
    execution,
    approved_transfer,
):

    first = execute(
        execution,
        approved_transfer,
    )

    second = execute(
        execution,
        approved_transfer,
    )

    assert first.id == second.id

    assert second.status == TransactionStatus.COMPLETED

    transfer, _, _ = approved_transfer

    with db_session.begin():

        source = db_session.get(
            Account,
            transfer.source_account_id,
        )

        destination = db_session.get(
            Account,
            transfer.destination_account_id,
        )

        assert source.balance == Decimal("99000.00")

        assert destination.balance == Decimal("11000.00")


# --------------------------------------------------
# Atomic rollback
# --------------------------------------------------


def test_execution_failure_preserves_balances(
    db_session,
    execution,
    approved_transfer,
):

    transfer, transaction_id, confirmation_id = (
        approved_transfer
    )

    with patch.object(
        execution,
        "_record_execution_audit",
        side_effect=RuntimeError("Audit failed."),
    ):

        with pytest.raises(RuntimeError):

            execute(execution, approved_transfer)

    assert_unchanged_balances(
        db_session,
        transfer,
    )

    with db_session.begin():

        transaction = db_session.get(
            Transaction,
            transaction_id,
        )

        confirmation = db_session.get(
            TransferConfirmation,
            confirmation_id,
        )

        assert transaction.status == (
            TransactionStatus.APPROVED.value
        )

        # Consent was accepted in an earlier transaction.
        # Execution rollback must not erase that consent.

        assert confirmation.consumed_at is not None


# --------------------------------------------------
# Audit verification
# --------------------------------------------------


def test_execution_audit_contains_confirmation(
    db_session,
    execution,
    approved_transfer,
):

    transfer, transaction_id, confirmation_id = (
        approved_transfer
    )

    request_id = uuid4()

    execution.execute_approved(
        user_id=transfer.customer_id,
        transaction_id=transaction_id,
        request_id=request_id,
    )

    with db_session.begin():

        audit = db_session.execute(
            select(AuditLog)
            .where(
                AuditLog.transaction_id == transaction_id,
                AuditLog.action == "TRANSFER_COMPLETED",
            )
        ).scalar_one()

        assert audit.request_id == request_id

        assert audit.event_details[
            "confirmation_verified"
        ] is True

        assert audit.event_details[
            "confirmation_id"
        ] == str(confirmation_id)