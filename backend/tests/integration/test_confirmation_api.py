from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import pytest

from app.api.deps import get_current_user

from app.core.exceptions import (
    ConflictException,
    NotFoundException,
)

from app.main import fastapi_app

from app.models import (
    UserRole,
    TransactionStatus,
)

from app.schemas.confirmation import (
    ConfirmationEvidence,
    TransferSnapshot,
)

from tests.api.test_transaction_api import (
    api_client,
    customer,
    payload,
    transaction_response,
    transfer_service,
    TRUSTED_HEADERS,
)


pytestmark = pytest.mark.api

BASE_URL = "/api/v1/transactions"


# --------------------------------------------------
# Fixtures
# --------------------------------------------------

@pytest.fixture
def evidence(
    customer,
    transaction_response,
):

    now = datetime.now(timezone.utc)

    return ConfirmationEvidence(
        confirmation_id=uuid4(),
        transfer=TransferSnapshot(
            customer_id=customer.id,
            transaction_id=transaction_response.id,
            source_account_id=(
                transaction_response.source_account_id
            ),
            beneficiary_id=(
                transaction_response.beneficiary_id
            ),
            destination_account_id=uuid4(),
            amount=transaction_response.amount,
            currency="INR",
            description=transaction_response.description,
        ),
        issued_at=now,
        expires_at=now + timedelta(seconds=300),
    )


@pytest.fixture
def confirmation_service(
    transfer_service,
    evidence,
    transaction_response,
):

    transfer_service.issue_confirmation.return_value = (
        evidence
    )

    transfer_service.confirm_transfer.return_value = (
        transaction_response.model_copy(
            update={
                "status": TransactionStatus.APPROVED
            }
        )
    )

    return transfer_service


@pytest.fixture
def confirmation_payload(evidence):

    return {
        "confirmation_id": str(
            evidence.confirmation_id
        ),
        "confirmed": True,
    }


def confirmation_url(evidence):

    return (
        f"{BASE_URL}/"
        f"{evidence.transfer.transaction_id}/confirmation"
    )


def confirm_url(evidence):

    return (
        f"{BASE_URL}/"
        f"{evidence.transfer.transaction_id}/confirm"
    )


# --------------------------------------------------
# Confirmation issuance
# --------------------------------------------------

def test_issue_confirmation(
    api_client,
    customer,
    evidence,
    confirmation_service,
):

    response = api_client.post(
        confirmation_url(evidence),
        headers=TRUSTED_HEADERS,
    )

    assert response.status_code == 200

    data = response.json()

    assert data["confirmation_id"] == str(
        evidence.confirmation_id
    )

    assert data["transaction_id"] == str(
        evidence.transfer.transaction_id
    )

    assert data["amount"] == "5000.00"

    assert data["currency"] == "INR"

    assert data["confirmed_at"] is None

    assert "no-store" in (
        response.headers["Cache-Control"]
    )

    confirmation_service.issue_confirmation.assert_called_once_with(
        user_id=customer.id,
        transaction_id=evidence.transfer.transaction_id,
    )


def test_confirmation_response_hides_internal_fields(
    api_client,
    evidence,
    confirmation_service,
):

    response = api_client.post(
        confirmation_url(evidence),
        headers=TRUSTED_HEADERS,
    )

    assert response.status_code == 200

    data = response.json()

    assert "customer_id" not in data
    assert "destination_account_id" not in data
    assert "consumed_at" not in data
    assert "risk_score" not in data
    assert "transfer" not in data


def test_existing_confirmation_reused(
    api_client,
    evidence,
    confirmation_service,
):

    first = api_client.post(
        confirmation_url(evidence),
        headers=TRUSTED_HEADERS,
    )

    second = api_client.post(
        confirmation_url(evidence),
        headers=TRUSTED_HEADERS,
    )

    assert first.status_code == 200
    assert second.status_code == 200

    assert first.json()["confirmation_id"] == (
        second.json()["confirmation_id"]
    )

    assert (
        confirmation_service.issue_confirmation.call_count
        == 2
    )


# --------------------------------------------------
# Explicit customer confirmation
# --------------------------------------------------

def test_confirm_low_risk_transfer(
    api_client,
    customer,
    evidence,
    confirmation_service,
    confirmation_payload,
):

    response = api_client.post(
        confirm_url(evidence),
        json=confirmation_payload,
        headers=TRUSTED_HEADERS,
    )

    assert response.status_code == 200

    assert response.json()["status"] == "APPROVED"

    assert "no-store" in (
        response.headers["Cache-Control"]
    )

    arguments = (
        confirmation_service.confirm_transfer
        .call_args.kwargs
    )

    assert arguments["user_id"] == customer.id

    assert arguments["transaction_id"] == (
        evidence.transfer.transaction_id
    )

    assert arguments["confirmation_id"] == (
        evidence.confirmation_id
    )

    assert str(arguments["request_id"]) == (
        response.headers["X-Request-ID"]
    )

    confirmation_service._execute_approved_transfer.assert_not_called()


def test_confirm_transfer_requiring_review(
    api_client,
    evidence,
    confirmation_service,
    confirmation_payload,
    transaction_response,
):

    confirmation_service.confirm_transfer.return_value = (
        transaction_response.model_copy(
            update={
                "status": TransactionStatus.PENDING_REVIEW
            }
        )
    )

    response = api_client.post(
        confirm_url(evidence),
        json=confirmation_payload,
        headers=TRUSTED_HEADERS,
    )

    assert response.status_code == 200

    assert response.json()["status"] == (
        "PENDING_REVIEW"
    )

    confirmation_service._execute_approved_transfer.assert_not_called()


# --------------------------------------------------
# Explicit consent validation
# --------------------------------------------------

@pytest.mark.parametrize(
    "value",
    [
        False,
        "true",
        "false",
        1,
        0,
        None,
    ],
)
def test_invalid_explicit_consent(
    api_client,
    evidence,
    confirmation_service,
    confirmation_payload,
    value,
):

    confirmation_payload["confirmed"] = value

    response = api_client.post(
        confirm_url(evidence),
        json=confirmation_payload,
        headers=TRUSTED_HEADERS,
    )

    assert response.status_code == 422

    confirmation_service.confirm_transfer.assert_not_called()


@pytest.mark.parametrize(
    "field",
    [
        "confirmation_id",
        "confirmed",
    ],
)
def test_missing_required_confirmation_field(
    api_client,
    evidence,
    confirmation_service,
    confirmation_payload,
    field,
):

    confirmation_payload.pop(field)

    response = api_client.post(
        confirm_url(evidence),
        json=confirmation_payload,
        headers=TRUSTED_HEADERS,
    )

    assert response.status_code == 422

    confirmation_service.confirm_transfer.assert_not_called()


@pytest.mark.parametrize(
    "confirmation_id",
    [
        "invalid-uuid",
        str(UUID(int=0)),
        None,
        123,
    ],
)
def test_invalid_confirmation_id(
    api_client,
    evidence,
    confirmation_service,
    confirmation_payload,
    confirmation_id,
):

    confirmation_payload["confirmation_id"] = (
        confirmation_id
    )

    response = api_client.post(
        confirm_url(evidence),
        json=confirmation_payload,
        headers=TRUSTED_HEADERS,
    )

    assert response.status_code == 422

    confirmation_service.confirm_transfer.assert_not_called()


# --------------------------------------------------
# Prevent client-controlled security decisions
# --------------------------------------------------

@pytest.mark.parametrize(
    "field,value",
    [
        ("user_id", str(uuid4())),
        ("customer_id", str(uuid4())),
        ("transaction_id", str(uuid4())),
        ("status", "APPROVED"),
        ("amount", "1.00"),
        ("risk_score", 0),
        ("human_review_approved", True),
        ("consumed_at", "2026-01-01T00:00:00Z"),
    ],
)
def test_reject_internal_confirmation_fields(
    api_client,
    evidence,
    confirmation_service,
    confirmation_payload,
    field,
    value,
):

    confirmation_payload[field] = value

    response = api_client.post(
        confirm_url(evidence),
        json=confirmation_payload,
        headers=TRUSTED_HEADERS,
    )

    assert response.status_code == 422

    confirmation_service.confirm_transfer.assert_not_called()


# --------------------------------------------------
# Authentication enforcement
# --------------------------------------------------

@pytest.mark.parametrize(
    "operation",
    ["confirmation", "confirm"],
)
def test_unauthenticated_confirmation_access(
    api_client,
    evidence,
    confirmation_service,
    confirmation_payload,
    operation,
):

    fastapi_app.dependency_overrides.pop(
        get_current_user
    )

    url = (
        f"{BASE_URL}/"
        f"{evidence.transfer.transaction_id}/{operation}"
    )

    response = api_client.post(
        url,
        json=confirmation_payload,
        headers=TRUSTED_HEADERS,
    )

    assert response.status_code == 401

    assert response.headers[
        "WWW-Authenticate"
    ] == "Bearer"

    confirmation_service.issue_confirmation.assert_not_called()

    confirmation_service.confirm_transfer.assert_not_called()


# --------------------------------------------------
# Role-based authorization
# --------------------------------------------------

@pytest.mark.parametrize(
    "role",
    [
        UserRole.REVIEWER.value,
        UserRole.ADMIN.value,
    ],
)
@pytest.mark.parametrize(
    "operation",
    ["confirmation", "confirm"],
)
def test_non_customer_confirmation_access(
    api_client,
    customer,
    evidence,
    confirmation_service,
    confirmation_payload,
    role,
    operation,
):

    customer.role = role

    url = (
        f"{BASE_URL}/"
        f"{evidence.transfer.transaction_id}/{operation}"
    )

    response = api_client.post(
        url,
        json=confirmation_payload,
        headers=TRUSTED_HEADERS,
    )

    assert response.status_code == 403

    confirmation_service.issue_confirmation.assert_not_called()

    confirmation_service.confirm_transfer.assert_not_called()


# --------------------------------------------------
# CSRF protection
# --------------------------------------------------

@pytest.mark.parametrize(
    "headers",
    [
        {},
        {
            "Origin": "http://localhost:5173",
        },
        {
            "X-CSRF-Protection": "1",
        },
        {
            "Origin": "https://untrusted.example.com",
            "X-CSRF-Protection": "1",
        },
        {
            "Origin": "http://localhost:5173",
            "X-CSRF-Protection": "0",
        },
    ],
)
@pytest.mark.parametrize(
    "operation",
    ["confirmation", "confirm"],
)
def test_confirmation_csrf_protection(
    api_client,
    evidence,
    confirmation_service,
    confirmation_payload,
    headers,
    operation,
):

    url = (
        f"{BASE_URL}/"
        f"{evidence.transfer.transaction_id}/{operation}"
    )

    response = api_client.post(
        url,
        json=confirmation_payload,
        headers=headers,
    )

    assert response.status_code == 403

    confirmation_service.issue_confirmation.assert_not_called()

    confirmation_service.confirm_transfer.assert_not_called()


# --------------------------------------------------
# Transaction ownership protection
# --------------------------------------------------

@pytest.mark.parametrize(
    "operation",
    ["confirmation", "confirm"],
)
def test_missing_or_foreign_transaction(
    api_client,
    evidence,
    confirmation_service,
    confirmation_payload,
    operation,
):

    confirmation_service.issue_confirmation.side_effect = (
        NotFoundException("Transaction not found.")
    )

    confirmation_service.confirm_transfer.side_effect = (
        NotFoundException("Transaction not found.")
    )

    url = (
        f"{BASE_URL}/{uuid4()}/{operation}"
    )

    response = api_client.post(
        url,
        json=confirmation_payload,
        headers=TRUSTED_HEADERS,
    )

    assert response.status_code == 404

    assert "no-store" in (
        response.headers["Cache-Control"]
    )


# --------------------------------------------------
# Transaction path validation
# --------------------------------------------------

@pytest.mark.parametrize(
    "transaction_id,expected_status",
    [
        ("invalid-id", 422),
        (str(UUID(int=0)), 400),
    ],
)
@pytest.mark.parametrize(
    "operation",
    ["confirmation", "confirm"],
)
def test_invalid_transaction_id(
    api_client,
    confirmation_service,
    confirmation_payload,
    transaction_id,
    expected_status,
    operation,
):

    response = api_client.post(
        f"{BASE_URL}/{transaction_id}/{operation}",
        json=confirmation_payload,
        headers=TRUSTED_HEADERS,
    )

    assert response.status_code == expected_status

    confirmation_service.issue_confirmation.assert_not_called()

    confirmation_service.confirm_transfer.assert_not_called()


# --------------------------------------------------
# Confirmation conflicts
# --------------------------------------------------

@pytest.mark.parametrize(
    "message",
    [
        "Confirmation has expired.",
        "Confirmation has already been consumed.",
        "Confirmation is unavailable or superseded.",
        "Confirmation does not match the transaction details.",
        "Transaction safety validation failed.",
    ],
)
def test_confirmation_conflict(
    api_client,
    evidence,
    confirmation_service,
    confirmation_payload,
    message,
):

    confirmation_service.confirm_transfer.side_effect = (
        ConflictException(message)
    )

    response = api_client.post(
        confirm_url(evidence),
        json=confirmation_payload,
        headers=TRUSTED_HEADERS,
    )

    assert response.status_code == 409

    assert "no-store" in (
        response.headers["Cache-Control"]
    )


def test_confirmation_issuance_conflict(
    api_client,
    evidence,
    confirmation_service,
):

    confirmation_service.issue_confirmation.side_effect = (
        ConflictException(
            "Transaction is not eligible for confirmation."
        )
    )

    response = api_client.post(
        confirmation_url(evidence),
        headers=TRUSTED_HEADERS,
    )

    assert response.status_code == 409


# --------------------------------------------------
# Replay rejection
# --------------------------------------------------

def test_duplicate_confirmation_request(
    api_client,
    evidence,
    confirmation_service,
    confirmation_payload,
    transaction_response,
):

    approved = transaction_response.model_copy(
        update={
            "status": TransactionStatus.APPROVED
        }
    )

    confirmation_service.confirm_transfer.side_effect = [
        approved,
        ConflictException(
            "Confirmation has already been consumed."
        ),
    ]

    first = api_client.post(
        confirm_url(evidence),
        json=confirmation_payload,
        headers=TRUSTED_HEADERS,
    )

    second = api_client.post(
        confirm_url(evidence),
        json=confirmation_payload,
        headers=TRUSTED_HEADERS,
    )

    assert first.status_code == 200

    assert second.status_code == 409


# --------------------------------------------------
# No public approval or execution endpoints
# --------------------------------------------------

@pytest.mark.parametrize(
    "operation",
    ["approve", "execute", "consume"],
)
def test_no_public_privileged_endpoint(
    api_client,
    evidence,
    confirmation_service,
    operation,
):

    response = api_client.post(
        f"{BASE_URL}/"
        f"{evidence.transfer.transaction_id}/{operation}",
        headers=TRUSTED_HEADERS,
    )

    assert response.status_code == 404

    confirmation_service.confirm_transfer.assert_not_called()

    confirmation_service._execute_approved_transfer.assert_not_called()


# --------------------------------------------------
# Validation error privacy
# --------------------------------------------------

def test_confirmation_validation_error_privacy(
    api_client,
    evidence,
    confirmation_service,
    confirmation_payload,
):

    sensitive_value = "private-test-value"

    confirmation_payload["password"] = sensitive_value

    response = api_client.post(
        confirm_url(evidence),
        json=confirmation_payload,
        headers=TRUSTED_HEADERS,
    )

    assert response.status_code == 422

    assert sensitive_value not in response.text

    assert response.json()["error"]["details"] == []

    confirmation_service.confirm_transfer.assert_not_called()