from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

import pytest

from fastapi.testclient import TestClient

from sqlalchemy import select

from app.api.deps import get_current_user

from app.db.session import get_db

from app.main import app, fastapi_app

from app.models import (
    Account,
    Transaction,
    TransactionStatus,
    TransferConfirmation,
    UserRole,
)

from app.services.transfer_confirmation_service import (
    TransferConfirmationService,
)

from app.services.transfer_execution_service import (
    TransferExecutionService,
)

from tests.api.test_transaction_api import (
    TRUSTED_HEADERS,
)

from tests.integration.test_transfer_confirmation_workflow import (
    prepared_transfer,
    transfer,
)


pytestmark = pytest.mark.integration

BASE_URL = "/api/v1/transactions"


# --------------------------------------------------
# Database-backed API client
# --------------------------------------------------

@pytest.fixture
def database_api_client(
    test_engine,
    db_session,
    prepared_transfer,
):

    from sqlalchemy.orm import Session

    with db_session.begin():

        recipient_id = db_session.get(
            Account,
            prepared_transfer.destination_account_id,
        ).user_id

    identity = SimpleNamespace(
        id=prepared_transfer.customer_id,
        role=UserRole.CUSTOMER.value,
        is_active=True,
    )

    # Use the same test connection so the API can
    # access data created inside the outer transaction.

    connection = db_session.get_bind()

    def override_get_db():

        with Session(
            bind=connection,
            autoflush=False,
            expire_on_commit=False,
            join_transaction_mode="create_savepoint",
        ) as session:

            yield session

    previous_overrides = (
        fastapi_app.dependency_overrides.copy()
    )

    fastapi_app.dependency_overrides[
        get_current_user
    ] = lambda: identity

    fastapi_app.dependency_overrides[
        get_db
    ] = override_get_db

    try:

        with TestClient(
            app,
            raise_server_exceptions=False,
        ) as client:

            yield client, identity, recipient_id

    finally:

        fastapi_app.dependency_overrides.clear()

        fastapi_app.dependency_overrides.update(
            previous_overrides
        )


# --------------------------------------------------
# Request helpers
# --------------------------------------------------

def initiate_api(
    client,
    transfer,
    *,
    amount="1000.00",
):

    response = client.post(
        f"{BASE_URL}/transfer",
        headers=TRUSTED_HEADERS,
        json={
            "source_account_id": str(
                transfer.source_account_id
            ),
            "beneficiary_id": str(
                transfer.beneficiary_id
            ),
            "amount": amount,
            "idempotency_key": str(uuid4()),
            "description": "Database API transfer",
        },
    )

    assert response.status_code == 201, response.text

    return response.json()


def issue_api(client, transaction_id):

    response = client.post(
        f"{BASE_URL}/{transaction_id}/confirmation",
        headers=TRUSTED_HEADERS,
    )

    assert response.status_code == 200, response.text

    return response.json()


def confirm_api(
    client,
    transaction_id,
    confirmation_id,
):

    return client.post(
        f"{BASE_URL}/{transaction_id}/confirm",
        headers=TRUSTED_HEADERS,
        json={
            "confirmation_id": confirmation_id,
            "confirmed": True,
        },
    )


def assert_original_balances(db_session, transfer):

    with db_session.begin():

        source = db_session.get(
            Account,
            transfer.source_account_id,
        )

        destination = db_session.get(
            Account,
            transfer.destination_account_id,
        )

        db_session.refresh(source)
        db_session.refresh(destination)

        assert source.balance == Decimal("100000.00")

        assert destination.balance == Decimal("10000.00")


# --------------------------------------------------
# Complete confirmation and execution lifecycle
# --------------------------------------------------

def test_database_api_confirmation_lifecycle(
    database_api_client,
    db_session,
    prepared_transfer,
):

    from uuid import UUID

    client, _, _ = database_api_client

    transaction = initiate_api(
        client,
        prepared_transfer,
    )

    assert transaction["status"] == "PENDING"

    evidence = issue_api(
        client,
        transaction["id"],
    )

    assert evidence["amount"] == "1000.00"

    assert evidence["confirmed_at"] is None

    response = confirm_api(
        client,
        transaction["id"],
        evidence["confirmation_id"],
    )

    assert response.status_code == 200, response.text

    assert response.json()["status"] == "APPROVED"

    assert_original_balances(
        db_session,
        prepared_transfer,
    )

    with db_session.begin():

        confirmation = db_session.get(
            TransferConfirmation,
            UUID(evidence["confirmation_id"]),
        )

        assert confirmation.confirmed_at is not None

        assert confirmation.consumed_at is not None

    # Execute using the internal service.
    # No public execution endpoint is introduced.

    result = TransferExecutionService(
        db_session
    ).execute_approved(
        user_id=prepared_transfer.customer_id,
        transaction_id=UUID(transaction["id"]),
    )

    assert result.status == TransactionStatus.COMPLETED

    with db_session.begin():

        source = db_session.get(
            Account,
            prepared_transfer.source_account_id,
        )

        destination = db_session.get(
            Account,
            prepared_transfer.destination_account_id,
        )

        db_session.refresh(source)
        db_session.refresh(destination)

        assert source.balance == Decimal("99000.00")

        assert destination.balance == Decimal("11000.00")

    history = client.get(
        f"{BASE_URL}/{transaction['id']}"
    )

    assert history.status_code == 200, history.text

    assert history.json()["status"] == "COMPLETED"


# --------------------------------------------------
# Database-backed replay protection
# --------------------------------------------------

def test_database_api_confirmation_replay(
    database_api_client,
    db_session,
    prepared_transfer,
):

    from uuid import UUID

    client, _, _ = database_api_client

    transaction = initiate_api(
        client,
        prepared_transfer,
    )

    evidence = issue_api(
        client,
        transaction["id"],
    )

    first = confirm_api(
        client,
        transaction["id"],
        evidence["confirmation_id"],
    )

    second = confirm_api(
        client,
        transaction["id"],
        evidence["confirmation_id"],
    )

    assert first.status_code == 200
    assert second.status_code == 409

    with db_session.begin():

        confirmations = db_session.scalars(
            select(TransferConfirmation).where(
                TransferConfirmation.transaction_id
                == UUID(transaction["id"])
            )
        ).all()

        assert len(confirmations) == 1

        assert confirmations[0].consumed_at is not None

    assert_original_balances(
        db_session,
        prepared_transfer,
    )


# --------------------------------------------------
# Database-backed ownership protection
# --------------------------------------------------

def test_database_api_foreign_customer_blocked(
    database_api_client,
    db_session,
    prepared_transfer,
):

    client, identity, recipient_id = database_api_client

    transaction = initiate_api(
        client,
        prepared_transfer,
    )

    evidence = issue_api(
        client,
        transaction["id"],
    )

    identity.id = recipient_id

    try:

        issuance = client.post(
            f"{BASE_URL}/{transaction['id']}/confirmation",
            headers=TRUSTED_HEADERS,
        )

        confirmation = confirm_api(
            client,
            transaction["id"],
            evidence["confirmation_id"],
        )

        assert issuance.status_code == 404

        assert confirmation.status_code == 404

    finally:

        identity.id = prepared_transfer.customer_id

    response = confirm_api(
        client,
        transaction["id"],
        evidence["confirmation_id"],
    )

    assert response.status_code == 200

    assert response.json()["status"] == "APPROVED"

    assert_original_balances(
        db_session,
        prepared_transfer,
    )


# --------------------------------------------------
# Expiration and superseded confirmation protection
# --------------------------------------------------

def test_database_api_expired_confirmation_replacement(
    database_api_client,
    db_session,
    prepared_transfer,
):

    from uuid import UUID

    client, _, _ = database_api_client

    transaction = initiate_api(
        client,
        prepared_transfer,
    )

    original = issue_api(
        client,
        transaction["id"],
    )

    # Expire the original evidence without sleeping
    # or changing the application-wide clock.

    with db_session.begin():

        confirmation = db_session.get(
            TransferConfirmation,
            UUID(original["confirmation_id"]),
        )

        confirmation.issued_at -= timedelta(minutes=10)
        confirmation.expires_at -= timedelta(minutes=10)

    expired = confirm_api(
        client,
        transaction["id"],
        original["confirmation_id"],
    )

    assert expired.status_code == 409

    replacement = issue_api(
        client,
        transaction["id"],
    )

    assert (
        replacement["confirmation_id"]
        != original["confirmation_id"]
    )

    superseded = confirm_api(
        client,
        transaction["id"],
        original["confirmation_id"],
    )

    assert superseded.status_code == 409

    accepted = confirm_api(
        client,
        transaction["id"],
        replacement["confirmation_id"],
    )

    assert accepted.status_code == 200

    assert accepted.json()["status"] == "APPROVED"

    with db_session.begin():

        confirmations = db_session.scalars(
            select(TransferConfirmation).where(
                TransferConfirmation.transaction_id
                == UUID(transaction["id"])
            )
        ).all()

        assert len(confirmations) == 2

        assert sum(
            item.consumed_at is not None
            for item in confirmations
        ) == 1


# --------------------------------------------------
# Mandatory human review
# --------------------------------------------------

def test_database_api_confirmation_requires_review(
    database_api_client,
    db_session,
    prepared_transfer,
):

    from uuid import UUID

    from app.core.exceptions import ConflictException

    client, _, _ = database_api_client

    transaction = initiate_api(
        client,
        prepared_transfer,
        amount="90000.00",
    )

    assert transaction["status"] == "PENDING_REVIEW"

    evidence = issue_api(
        client,
        transaction["id"],
    )

    response = confirm_api(
        client,
        transaction["id"],
        evidence["confirmation_id"],
    )

    assert response.status_code == 200

    assert response.json()["status"] == "PENDING_REVIEW"

    with pytest.raises(ConflictException):

        TransferExecutionService(
            db_session
        ).execute_approved(
            user_id=prepared_transfer.customer_id,
            transaction_id=UUID(transaction["id"]),
        )

    assert_original_balances(
        db_session,
        prepared_transfer,
    )


# --------------------------------------------------
# Atomic rollback after confirmation failure
# --------------------------------------------------

def test_database_api_confirmation_rollback(
    database_api_client,
    db_session,
    prepared_transfer,
):

    from uuid import UUID

    client, _, _ = database_api_client

    transaction = initiate_api(
        client,
        prepared_transfer,
    )

    evidence = issue_api(
        client,
        transaction["id"],
    )

    original_consume = (
        TransferConfirmationService.consume_in_transaction
    )

    def fail_after_consumption(self, *args, **kwargs):

        original_consume(
            self,
            *args,
            **kwargs,
        )

        raise RuntimeError(
            "Simulated confirmation failure."
        )

    with patch.object(
        TransferConfirmationService,
        "consume_in_transaction",
        new=fail_after_consumption,
    ):

        failed = confirm_api(
            client,
            transaction["id"],
            evidence["confirmation_id"],
        )

    assert failed.status_code == 500

    with db_session.begin():

        confirmation = db_session.get(
            TransferConfirmation,
            UUID(evidence["confirmation_id"]),
        )

        stored_transaction = db_session.get(
            Transaction,
            UUID(transaction["id"]),
        )

        db_session.refresh(confirmation)
        db_session.refresh(stored_transaction)

        assert confirmation.confirmed_at is None

        assert confirmation.consumed_at is None

        assert stored_transaction.status == (
            TransactionStatus.PENDING.value
        )

    # The failed request must not prevent a valid retry.

    retry = confirm_api(
        client,
        transaction["id"],
        evidence["confirmation_id"],
    )

    assert retry.status_code == 200

    assert retry.json()["status"] == "APPROVED"

    assert_original_balances(
        db_session,
        prepared_transfer,
    )