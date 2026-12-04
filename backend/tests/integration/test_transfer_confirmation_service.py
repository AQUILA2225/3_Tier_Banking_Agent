from datetime import datetime, timedelta, timezone
from decimal import Decimal
from unittest.mock import patch
from uuid import uuid4

import pytest

from app.core.exceptions import (
    ConflictException,
    NotFoundException,
)
from app.guardrails.config import GuardrailConfig
from app.models import Transaction, TransactionStatus
from app.repositories.transfer_confirmation_repository import (
    TransferConfirmationRepository,
)
from app.services.transfer_confirmation_service import (
    TransferConfirmationService,
)

from tests.integration.test_transfer_confirmation_repository import (
    transfer,
)


pytestmark = pytest.mark.integration


NOW = datetime(
    2026, 1, 1, 12, 0,
    tzinfo=timezone.utc,
)


@pytest.fixture
def service(db_session):

    return TransferConfirmationService(db_session)


@pytest.fixture
def prepared_transfer(db_session, transfer):

    # Finish fixture setup so standalone service
    # methods can open their own transaction.
    db_session.commit()

    return transfer


@pytest.fixture(autouse=True)
def fixed_clock():

    with patch.object(
        TransferConfirmationService,
        "_now",
        return_value=NOW,
    ) as clock:

        yield clock


def issue(service, transfer):

    return service.issue_confirmation(
        user_id=transfer.customer_id,
        transaction_id=transfer.transaction_id,
    )


def confirm(service, transfer, evidence):

    return service.confirm_transfer(
        user_id=transfer.customer_id,
        transaction_id=transfer.transaction_id,
        confirmation_id=evidence.confirmation_id,
    )


def consume(service, transfer, evidence):

    with service.db.begin():

        return service.consume_in_transaction(
            user_id=transfer.customer_id,
            transaction_id=transfer.transaction_id,
            confirmation_id=evidence.confirmation_id,
        )


# --------------------------------------------------
# Confirmation issuance
# --------------------------------------------------


def test_issue_confirmation(
    service,
    prepared_transfer,
):

    evidence = issue(service, prepared_transfer)

    assert evidence.confirmation_id is not None
    assert evidence.transfer == prepared_transfer
    assert evidence.issued_at == NOW

    assert evidence.expires_at == (
        NOW + timedelta(seconds=300)
    )

    assert evidence.confirmed_at is None
    assert evidence.consumed_at is None


def test_reuse_valid_confirmation(
    service,
    prepared_transfer,
):

    first = issue(service, prepared_transfer)
    second = issue(service, prepared_transfer)

    assert first == second


def test_custom_confirmation_ttl(
    db_session,
    prepared_transfer,
):

    service = TransferConfirmationService(
        db_session,
        config=GuardrailConfig(
            confirmation_ttl_seconds=60
        ),
    )

    evidence = issue(service, prepared_transfer)

    assert evidence.expires_at == (
        NOW + timedelta(seconds=60)
    )


def test_replace_expired_confirmation(
    service,
    prepared_transfer,
    fixed_clock,
):

    first = issue(service, prepared_transfer)

    fixed_clock.return_value = (
        NOW + timedelta(seconds=300)
    )

    second = issue(service, prepared_transfer)

    assert (
        first.confirmation_id
        != second.confirmation_id
    )

    assert second.confirmed_at is None


def test_wrong_transaction_owner(
    db_session,
    service,
    prepared_transfer,
):

    from app.models import Account

    with db_session.begin():

        destination = db_session.get(
            Account,
            prepared_transfer.destination_account_id,
        )

        other_customer_id = destination.user_id

    with pytest.raises(NotFoundException):

        service.issue_confirmation(
            user_id=other_customer_id,
            transaction_id=prepared_transfer.transaction_id,
        )
        
def test_missing_transaction(
    service,
    prepared_transfer,
):

    with pytest.raises(NotFoundException):

        service.issue_confirmation(
            user_id=prepared_transfer.customer_id,
            transaction_id=uuid4(),
        )


@pytest.mark.parametrize(
    "status",
    [
        TransactionStatus.APPROVED.value,
        TransactionStatus.REJECTED.value,
    ],
)
def test_invalid_transaction_status(
    db_session,
    service,
    prepared_transfer,
    status,
):

    with db_session.begin():

        transaction = db_session.get(
            Transaction,
            prepared_transfer.transaction_id,
        )

        transaction.status = status

    with pytest.raises(ConflictException):

        issue(service, prepared_transfer)


def test_pending_review_can_issue_confirmation(
    db_session,
    service,
    prepared_transfer,
):

    with db_session.begin():

        transaction = db_session.get(
            Transaction,
            prepared_transfer.transaction_id,
        )

        transaction.status = (
            TransactionStatus.PENDING_REVIEW.value
        )

    evidence = issue(service, prepared_transfer)

    assert evidence.confirmation_id is not None


# --------------------------------------------------
# Explicit customer confirmation
# --------------------------------------------------


def test_confirm_transfer(
    service,
    prepared_transfer,
):

    evidence = issue(service, prepared_transfer)

    confirmed = confirm(
        service,
        prepared_transfer,
        evidence,
    )

    assert confirmed.confirmed_at == NOW
    assert confirmed.consumed_at is None

    assert confirmed.transfer == evidence.transfer


def test_duplicate_confirmation_blocked(
    service,
    prepared_transfer,
):

    evidence = issue(service, prepared_transfer)

    confirm(service, prepared_transfer, evidence)

    with pytest.raises(ConflictException):

        confirm(service, prepared_transfer, evidence)


def test_expired_confirmation_blocked(
    service,
    prepared_transfer,
    fixed_clock,
):

    evidence = issue(service, prepared_transfer)

    fixed_clock.return_value = evidence.expires_at

    with pytest.raises(ConflictException):

        confirm(service, prepared_transfer, evidence)


def test_unknown_confirmation_blocked(
    service,
    prepared_transfer,
):

    issue(service, prepared_transfer)

    with pytest.raises(ConflictException):

        service.confirm_transfer(
            user_id=prepared_transfer.customer_id,
            transaction_id=prepared_transfer.transaction_id,
            confirmation_id=uuid4(),
        )


def test_superseded_confirmation_blocked(
    service,
    prepared_transfer,
    fixed_clock,
):

    first = issue(service, prepared_transfer)

    fixed_clock.return_value = first.expires_at

    second = issue(service, prepared_transfer)

    assert first.confirmation_id != second.confirmation_id

    with pytest.raises(ConflictException):

        confirm(service, prepared_transfer, first)


@pytest.mark.parametrize(
    "field,value",
    [
        ("amount", Decimal("9000.00")),
        ("description", "Modified description"),
    ],
)
def test_modified_transaction_blocked(
    db_session,
    service,
    prepared_transfer,
    field,
    value,
):

    evidence = issue(service, prepared_transfer)

    with db_session.begin():

        transaction = db_session.get(
            Transaction,
            prepared_transfer.transaction_id,
        )

        setattr(transaction, field, value)

    with pytest.raises(ConflictException):

        confirm(service, prepared_transfer, evidence)


# --------------------------------------------------
# Confirmation consumption
# --------------------------------------------------


def test_consume_confirmed_evidence(
    service,
    prepared_transfer,
):

    evidence = issue(service, prepared_transfer)

    confirm(service, prepared_transfer, evidence)

    consumed = consume(
        service,
        prepared_transfer,
        evidence,
    )

    assert consumed.confirmed_at == NOW
    assert consumed.consumed_at == NOW


def test_unconfirmed_evidence_cannot_be_consumed(
    service,
    prepared_transfer,
):

    evidence = issue(service, prepared_transfer)

    with pytest.raises(ConflictException):

        consume(service, prepared_transfer, evidence)


def test_consumption_replay_blocked(
    service,
    prepared_transfer,
):

    evidence = issue(service, prepared_transfer)

    confirm(service, prepared_transfer, evidence)

    consume(service, prepared_transfer, evidence)

    with pytest.raises(ConflictException):

        consume(service, prepared_transfer, evidence)


def test_expired_confirmed_evidence_cannot_be_consumed(
    service,
    prepared_transfer,
    fixed_clock,
):

    evidence = issue(service, prepared_transfer)

    confirm(service, prepared_transfer, evidence)

    fixed_clock.return_value = evidence.expires_at

    with pytest.raises(ConflictException):

        consume(service, prepared_transfer, evidence)


def test_new_confirmation_after_consumption_blocked(
    service,
    prepared_transfer,
):

    evidence = issue(service, prepared_transfer)

    confirm(service, prepared_transfer, evidence)

    consume(service, prepared_transfer, evidence)

    with pytest.raises(ConflictException):

        issue(service, prepared_transfer)


def test_modified_transaction_cannot_consume(
    db_session,
    service,
    prepared_transfer,
):

    evidence = issue(service, prepared_transfer)

    confirm(service, prepared_transfer, evidence)

    with db_session.begin():

        transaction = db_session.get(
            Transaction,
            prepared_transfer.transaction_id,
        )

        transaction.amount = Decimal("15000.00")

    with pytest.raises(ConflictException):

        consume(service, prepared_transfer, evidence)


# --------------------------------------------------
# Transaction boundaries and rollback
# --------------------------------------------------


def test_consume_requires_active_transaction(
    service,
    prepared_transfer,
):

    evidence = issue(service, prepared_transfer)

    with pytest.raises(RuntimeError):

        service.consume_in_transaction(
            user_id=prepared_transfer.customer_id,
            transaction_id=prepared_transfer.transaction_id,
            confirmation_id=evidence.confirmation_id,
        )


def test_issue_requires_clean_session(
    db_session,
    service,
    prepared_transfer,
):

    with db_session.begin():

        with pytest.raises(RuntimeError):

            issue(service, prepared_transfer)


def test_issue_in_transaction(
    db_session,
    service,
    prepared_transfer,
):

    with db_session.begin():

        evidence = service.issue_in_transaction(
            user_id=prepared_transfer.customer_id,
            transaction_id=prepared_transfer.transaction_id,
        )

        assert evidence.confirmation_id is not None


def test_issue_rollback(
    db_session,
    service,
    prepared_transfer,
):

    confirmation_id = None

    with pytest.raises(RuntimeError):

        with db_session.begin():

            evidence = service.issue_in_transaction(
                user_id=prepared_transfer.customer_id,
                transaction_id=prepared_transfer.transaction_id,
            )

            confirmation_id = evidence.confirmation_id

            raise RuntimeError("Simulated workflow failure.")

    assert confirmation_id is not None

    with db_session.begin():

        repository = TransferConfirmationRepository(
            db_session
        )

        result = repository.get_by_id_and_customer_id(
            confirmation_id,
            prepared_transfer.customer_id,
        )

        assert result is None


def test_consumption_rollback(
    db_session,
    service,
    prepared_transfer,
):

    evidence = issue(service, prepared_transfer)

    confirm(service, prepared_transfer, evidence)

    with pytest.raises(RuntimeError):

        with db_session.begin():

            service.consume_in_transaction(
                user_id=prepared_transfer.customer_id,
                transaction_id=prepared_transfer.transaction_id,
                confirmation_id=evidence.confirmation_id,
            )

            raise RuntimeError("Simulated workflow failure.")

    with db_session.begin():

        repository = TransferConfirmationRepository(
            db_session
        )

        result = repository.get_by_id_and_customer_id(
            evidence.confirmation_id,
            prepared_transfer.customer_id,
        )

        assert result.confirmed_at is not None
        assert result.consumed_at is None


def test_confirmation_does_not_approve_transaction(
    db_session,
    service,
    prepared_transfer,
):

    evidence = issue(service, prepared_transfer)

    confirm(service, prepared_transfer, evidence)

    with db_session.begin():

        transaction = db_session.get(
            Transaction,
            prepared_transfer.transaction_id,
        )

        assert transaction.status == (
            TransactionStatus.PENDING.value
        )


# --------------------------------------------------
# Configuration validation
# --------------------------------------------------


@pytest.mark.parametrize(
    "config",
    [None, {}, True, "invalid", 123],
)
def test_invalid_configuration(db_session, config):

    with pytest.raises(TypeError):

        TransferConfirmationService(
            db_session,
            config=config,
        )