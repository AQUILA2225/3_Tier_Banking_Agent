from datetime import datetime, timezone
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest

from fastapi.testclient import TestClient

from app.api.deps import get_current_user

from app.api.v1.endpoints import transactions

from app.core.exceptions import NotFoundException

from app.db.session import get_db

from app.main import app, fastapi_app

from app.models import UserRole, TransactionStatus

from app.schemas.transaction import (
    TransactionResponse,
    TransactionListResponse
)

from app.services.transfer_idempotency_service import (
    IdempotencyResult,
    IdempotencyConflictException
)


pytestmark = pytest.mark.api


TRUSTED_HEADERS = {
    "Origin": "http://localhost:5173",
    "X-CSRF-Protection": "1"
}


# --------------------------------------------------
# Fixtures
# --------------------------------------------------

@pytest.fixture
def customer():

    return SimpleNamespace(
        id=uuid4(),
        role=UserRole.CUSTOMER.value,
        is_active=True
    )


@pytest.fixture
def payload():

    return {
        "source_account_id": str(uuid4()),
        "beneficiary_id": str(uuid4()),
        "amount": "5000.00",
        "idempotency_key": str(uuid4()),
        "description": "Test transfer"
    }


@pytest.fixture
def transaction_response(payload):

    now = datetime.now(timezone.utc)

    return TransactionResponse(
        id=uuid4(),
        source_account_id=payload["source_account_id"],
        beneficiary_id=payload["beneficiary_id"],
        amount=Decimal(payload["amount"]),
        currency="INR",
        status=TransactionStatus.PENDING,
        description=payload["description"],
        created_at=now,
        updated_at=now
    )


@pytest.fixture
def transfer_service(
    monkeypatch,
    transaction_response
):

    service = Mock()

    service.initiate_transfer.return_value = (
        IdempotencyResult(
            transaction=transaction_response,
            created=True
        )
    )

    monkeypatch.setattr(
        transactions,
        "TransferService",
        Mock(return_value=service)
    )

    return service


@pytest.fixture
def history_service(
    monkeypatch,
    transaction_response
):

    service = Mock()

    service.list_transactions.return_value = (
        TransactionListResponse(
            transactions=(transaction_response,),
            total=1,
            limit=20,
            offset=0
        )
    )

    service.get_transaction.return_value = (
        transaction_response
    )

    monkeypatch.setattr(
        transactions,
        "TransactionHistoryService",
        Mock(return_value=service)
    )

    return service


@pytest.fixture
def api_client(customer):

    previous_overrides = (
        fastapi_app.dependency_overrides.copy()
    )

    fastapi_app.dependency_overrides[
        get_current_user
    ] = lambda: customer

    fastapi_app.dependency_overrides[
        get_db
    ] = lambda: Mock()

    try:

        with TestClient(
            app,
            raise_server_exceptions=False
        ) as client:

            yield client

    finally:

        fastapi_app.dependency_overrides.clear()

        fastapi_app.dependency_overrides.update(
            previous_overrides
        )


# --------------------------------------------------
# Transfer initiation
# --------------------------------------------------

def test_create_transfer(
    api_client,
    payload,
    customer,
    transfer_service
):

    response = api_client.post(
        "/api/v1/transactions/transfer",
        json=payload,
        headers=TRUSTED_HEADERS
    )

    assert response.status_code == 201

    assert response.json()["status"] == "PENDING"

    assert response.json()["amount"] == "5000.00"

    arguments = (
        transfer_service.initiate_transfer.call_args.kwargs
    )

    assert arguments["user_id"] == customer.id

    assert arguments["request"].amount == (
        Decimal("5000.00")
    )

    assert arguments["request_id"] is not None

    assert str(arguments["request_id"]) == (
        response.headers["X-Request-ID"]
    )

    assert "no-store" in (
        response.headers["Cache-Control"]
    )


def test_idempotent_replay(
    api_client,
    payload,
    transfer_service,
    transaction_response
):

    transfer_service.initiate_transfer.return_value = (
        IdempotencyResult(
            transaction=transaction_response,
            created=False
        )
    )

    response = api_client.post(
        "/api/v1/transactions/transfer",
        json=payload,
        headers=TRUSTED_HEADERS
    )

    assert response.status_code == 200

    assert response.json()["id"] == str(
        transaction_response.id
    )


def test_idempotency_conflict(
    api_client,
    payload,
    transfer_service
):

    transfer_service.initiate_transfer.side_effect = (
        IdempotencyConflictException()
    )

    response = api_client.post(
        "/api/v1/transactions/transfer",
        json=payload,
        headers=TRUSTED_HEADERS
    )

    assert response.status_code == 409

    assert "no-store" in (
        response.headers["Cache-Control"]
    )


# --------------------------------------------------
# Transfer request validation
# --------------------------------------------------

@pytest.mark.parametrize(
    "amount",
    [
        "0",
        "-1",
        "10.001",
        "NaN",
        100.50,
        True
    ]
)
def test_invalid_transfer_amount(
    api_client,
    payload,
    transfer_service,
    amount
):

    payload["amount"] = amount

    response = api_client.post(
        "/api/v1/transactions/transfer",
        json=payload,
        headers=TRUSTED_HEADERS
    )

    assert response.status_code == 422

    assert response.json()["error"]["details"] == []

    transfer_service.initiate_transfer.assert_not_called()


@pytest.mark.parametrize(
    "field",
    [
        "source_account_id",
        "beneficiary_id",
        "amount",
        "idempotency_key"
    ]
)
def test_missing_required_field(
    api_client,
    payload,
    transfer_service,
    field
):

    payload.pop(field)

    response = api_client.post(
        "/api/v1/transactions/transfer",
        json=payload,
        headers=TRUSTED_HEADERS
    )

    assert response.status_code == 422

    transfer_service.initiate_transfer.assert_not_called()


@pytest.mark.parametrize(
    "field, value",
    [
        ("status", "APPROVED"),
        ("initiated_by", str(uuid4())),
        ("destination_account_id", str(uuid4())),
        ("risk_score", 0),
        ("approved", True)
    ]
)
def test_reject_internal_fields(
    api_client,
    payload,
    transfer_service,
    field,
    value
):

    payload[field] = value

    response = api_client.post(
        "/api/v1/transactions/transfer",
        json=payload,
        headers=TRUSTED_HEADERS
    )

    assert response.status_code == 422

    transfer_service.initiate_transfer.assert_not_called()


# --------------------------------------------------
# CSRF and trusted-origin protection
# --------------------------------------------------

@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"Origin": "http://localhost:5173"},
        {"X-CSRF-Protection": "1"},
        {
            "Origin": "https://untrusted.example.com",
            "X-CSRF-Protection": "1"
        },
        {
            "Origin": "http://localhost:5173",
            "X-CSRF-Protection": "0"
        }
    ]
)
def test_untrusted_transfer_request(
    api_client,
    payload,
    transfer_service,
    headers
):

    response = api_client.post(
        "/api/v1/transactions/transfer",
        json=payload,
        headers=headers
    )

    assert response.status_code == 403

    transfer_service.initiate_transfer.assert_not_called()


# --------------------------------------------------
# Transaction history
# --------------------------------------------------

def test_transaction_history(
    api_client,
    customer,
    history_service
):

    response = api_client.get(
        "/api/v1/transactions"
    )

    assert response.status_code == 200

    data = response.json()

    assert data["total"] == 1
    assert data["limit"] == 20
    assert data["offset"] == 0
    assert len(data["transactions"]) == 1

    history_service.list_transactions.assert_called_once_with(
        user_id=customer.id,
        limit=20,
        offset=0
    )

    assert "no-store" in (
        response.headers["Cache-Control"]
    )


def test_custom_pagination(
    api_client,
    customer,
    history_service
):

    history_service.list_transactions.return_value = (
        TransactionListResponse(
            transactions=(),
            total=1,
            limit=10,
            offset=20
        )
    )

    response = api_client.get(
        "/api/v1/transactions",
        params={
            "limit": 10,
            "offset": 20
        }
    )

    assert response.status_code == 200

    assert response.json()["transactions"] == []

    assert response.json()["total"] == 1

    history_service.list_transactions.assert_called_once_with(
        user_id=customer.id,
        limit=10,
        offset=20
    )


@pytest.mark.parametrize(
    "params",
    [
        {"limit": 0},
        {"limit": -1},
        {"limit": 101},
        {"limit": "invalid"},
        {"offset": -1},
        {"offset": 2147483648},
        {"offset": "invalid"}
    ]
)
def test_invalid_pagination(
    api_client,
    history_service,
    params
):

    response = api_client.get(
        "/api/v1/transactions",
        params=params
    )

    assert response.status_code == 422

    history_service.list_transactions.assert_not_called()


# --------------------------------------------------
# Transaction details
# --------------------------------------------------

def test_transaction_details(
    api_client,
    customer,
    history_service,
    transaction_response
):

    transaction_id = transaction_response.id

    response = api_client.get(
        f"/api/v1/transactions/{transaction_id}"
    )

    assert response.status_code == 200

    assert response.json()["id"] == str(
        transaction_id
    )

    history_service.get_transaction.assert_called_once_with(
        user_id=customer.id,
        transaction_id=transaction_id
    )

    assert "no-store" in (
        response.headers["Cache-Control"]
    )


def test_missing_or_foreign_transaction(
    api_client,
    history_service
):

    history_service.get_transaction.side_effect = (
        NotFoundException(
            "Transaction not found."
        )
    )

    response = api_client.get(
        f"/api/v1/transactions/{uuid4()}"
    )

    assert response.status_code == 404

    assert "no-store" in (
        response.headers["Cache-Control"]
    )


def test_invalid_transaction_id(
    api_client,
    history_service
):

    response = api_client.get(
        "/api/v1/transactions/invalid-id"
    )

    assert response.status_code == 422

    history_service.get_transaction.assert_not_called()


# --------------------------------------------------
# Role-based access protection
# --------------------------------------------------

@pytest.mark.parametrize(
    "role",
    [
        UserRole.REVIEWER.value,
        UserRole.ADMIN.value
    ]
)
@pytest.mark.parametrize(
    "operation",
    [
        "initiate",
        "history",
        "details"
    ]
)
def test_non_customer_access(
    api_client,
    customer,
    payload,
    transfer_service,
    history_service,
    role,
    operation
):

    customer.role = role

    if operation == "initiate":

        response = api_client.post(
            "/api/v1/transactions/transfer",
            json=payload,
            headers=TRUSTED_HEADERS
        )

    elif operation == "history":

        response = api_client.get(
            "/api/v1/transactions"
        )

    else:

        response = api_client.get(
            f"/api/v1/transactions/{uuid4()}"
        )

    assert response.status_code == 403

    transfer_service.initiate_transfer.assert_not_called()

    history_service.list_transactions.assert_not_called()

    history_service.get_transaction.assert_not_called()


# --------------------------------------------------
# Authentication enforcement
# --------------------------------------------------

@pytest.mark.parametrize(
    "operation",
    [
        "initiate",
        "history",
        "details"
    ]
)
def test_unauthenticated_access(
    api_client,
    payload,
    transfer_service,
    history_service,
    operation
):

    fastapi_app.dependency_overrides.pop(
        get_current_user
    )

    if operation == "initiate":

        response = api_client.post(
            "/api/v1/transactions/transfer",
            json=payload,
            headers=TRUSTED_HEADERS
        )

    elif operation == "history":

        response = api_client.get(
            "/api/v1/transactions"
        )

    else:

        response = api_client.get(
            f"/api/v1/transactions/{uuid4()}"
        )

    assert response.status_code == 401

    assert response.headers[
        "WWW-Authenticate"
    ] == "Bearer"

    transfer_service.initiate_transfer.assert_not_called()

    history_service.list_transactions.assert_not_called()

    history_service.get_transaction.assert_not_called()


# --------------------------------------------------
# Response security
# --------------------------------------------------

def test_internal_fields_not_exposed(
    api_client,
    payload,
    transfer_service
):

    response = api_client.post(
        "/api/v1/transactions/transfer",
        json=payload,
        headers=TRUSTED_HEADERS
    )

    assert response.status_code == 201
    data = response.json()

    assert "initiated_by" not in data
    assert "destination_account_id" not in data
    assert "idempotency_key" not in data
    assert "failure_code" not in data

def test_no_public_execution_endpoint(
    api_client,
    transfer_service
):
    response = api_client.post(
        f"/api/v1/transactions/{uuid4()}/execute",
        headers=TRUSTED_HEADERS
    )

    assert response.status_code == 404
    transfer_service.initiate_transfer.assert_not_called()