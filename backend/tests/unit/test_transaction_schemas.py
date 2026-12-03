from datetime import datetime, timezone
from decimal import Decimal
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest

from pydantic import ValidationError

from app.models import TransactionStatus

from app.schemas.transaction import (
    TransferRequest,
    TransactionResponse,
    TransactionListResponse
)


pytestmark = pytest.mark.unit


# --------------------------------------------------
# Fixtures
# --------------------------------------------------

@pytest.fixture
def transfer_payload():

    return {
        "source_account_id": uuid4(),
        "beneficiary_id": uuid4(),
        "amount": "5000.00",
        "idempotency_key": uuid4(),
        "description": "Family expenses"
    }


@pytest.fixture
def transaction_payload():

    now = datetime.now(timezone.utc)

    return {
        "id": uuid4(),
        "source_account_id": uuid4(),
        "beneficiary_id": uuid4(),
        "amount": Decimal("5000.00"),
        "currency": "INR",
        "status": TransactionStatus.PENDING,
        "description": "Family expenses",
        "created_at": now,
        "updated_at": now
    }


@pytest.fixture
def transaction_response(transaction_payload):

    return TransactionResponse(
        **transaction_payload
    )


# --------------------------------------------------
# Valid monetary amounts
# --------------------------------------------------

@pytest.mark.parametrize(
    "amount, expected",
    [
        ("5000.00", Decimal("5000.00")),
        ("5000", Decimal("5000.00")),
        ("5000.5", Decimal("5000.50")),
        ("0.01", Decimal("0.01")),
        (5000, Decimal("5000.00")),
        (Decimal("100.50"), Decimal("100.50")),
        (
            "9999999999999999.99",
            Decimal("9999999999999999.99")
        )
    ]
)
def test_valid_transfer_amount(
    transfer_payload,
    amount,
    expected
):

    transfer_payload["amount"] = amount

    request = TransferRequest(
        **transfer_payload
    )

    assert request.amount == expected

    assert request.amount.as_tuple().exponent == -2

    assert isinstance(request.amount, Decimal)


# --------------------------------------------------
# Invalid monetary amounts
# --------------------------------------------------

@pytest.mark.parametrize(
    "amount",
    [
        "0",
        "0.00",
        "-100.00",
        "100.123",
        "100.000",
        "0.001",
        "10000000000000000.00",
        100.50,
        True,
        False,
        None,
        "",
        "abc",
        "NaN",
        "Infinity",
        "-Infinity",
        "1e3",
        " 100.00 ",
        "+100.00",
        "1,000.00",
        Decimal("NaN"),
        Decimal("Infinity"),
        Decimal("100.001"),
        Decimal("100.000")
    ]
)
def test_invalid_transfer_amount(
    transfer_payload,
    amount
):

    transfer_payload["amount"] = amount

    with pytest.raises(ValidationError):

        TransferRequest(
            **transfer_payload
        )


# --------------------------------------------------
# Required fields
# --------------------------------------------------

@pytest.mark.parametrize(
    "field",
    [
        "source_account_id",
        "beneficiary_id",
        "amount",
        "idempotency_key"
    ]
)
def test_required_transfer_fields(
    transfer_payload,
    field
):

    transfer_payload.pop(field)

    with pytest.raises(ValidationError):

        TransferRequest(
            **transfer_payload
        )


# --------------------------------------------------
# UUID validation
# --------------------------------------------------

@pytest.mark.parametrize(
    "field",
    [
        "source_account_id",
        "beneficiary_id",
        "idempotency_key"
    ]
)
@pytest.mark.parametrize(
    "invalid_value",
    [
        "invalid-uuid",
        UUID(int=0)
    ]
)
def test_invalid_uuid(
    transfer_payload,
    field,
    invalid_value
):

    transfer_payload[field] = invalid_value

    with pytest.raises(ValidationError):

        TransferRequest(
            **transfer_payload
        )


# --------------------------------------------------
# Protected fields
# --------------------------------------------------

@pytest.mark.parametrize(
    "field, value",
    [
        ("initiated_by", uuid4()),
        ("destination_account_id", uuid4()),
        ("status", "APPROVED"),
        ("currency", "USD"),
        ("failure_code", "NONE"),
        ("risk_score", 0),
        ("is_approved", True)
    ]
)
def test_protected_request_fields(
    transfer_payload,
    field,
    value
):

    transfer_payload[field] = value

    with pytest.raises(ValidationError):

        TransferRequest(
            **transfer_payload
        )


# --------------------------------------------------
# Description validation
# --------------------------------------------------

@pytest.mark.parametrize(
    "description, expected",
    [
        ("Family expenses", "Family expenses"),
        ("  Monthly rent  ", "Monthly rent"),
        (None, None),
        ("A" * 255, "A" * 255)
    ]
)
def test_valid_description(
    transfer_payload,
    description,
    expected
):

    transfer_payload["description"] = description

    request = TransferRequest(
        **transfer_payload
    )

    assert request.description == expected


@pytest.mark.parametrize(
    "description",
    [
        "",
        "   ",
        "A" * 256,
        "Family\nExpenses",
        "Family\tExpenses",
        123
    ]
)
def test_invalid_description(
    transfer_payload,
    description
):

    transfer_payload["description"] = description

    with pytest.raises(ValidationError):

        TransferRequest(
            **transfer_payload
        )


def test_optional_description(transfer_payload):

    transfer_payload.pop("description")

    request = TransferRequest(
        **transfer_payload
    )

    assert request.description is None


# --------------------------------------------------
# Schema immutability
# --------------------------------------------------

def test_transfer_request_is_immutable(
    transfer_payload
):

    request = TransferRequest(
        **transfer_payload
    )

    with pytest.raises(ValidationError):

        request.amount = Decimal("1.00")


# --------------------------------------------------
# Transaction response
# --------------------------------------------------

def test_transaction_response(
    transaction_response
):

    assert transaction_response.amount == (
        Decimal("5000.00")
    )

    assert transaction_response.currency == "INR"

    assert transaction_response.status == (
        TransactionStatus.PENDING
    )


def test_transaction_json_serialization(
    transaction_response
):

    data = transaction_response.model_dump(
        mode="json"
    )

    assert data["amount"] == "5000.00"

    assert data["status"] == "PENDING"

    assert isinstance(data["id"], str)


@pytest.mark.parametrize(
    "status",
    list(TransactionStatus)
)
def test_supported_transaction_statuses(
    transaction_payload,
    status
):

    transaction_payload["status"] = status

    response = TransactionResponse(
        **transaction_payload
    )

    assert response.status == status


def test_invalid_transaction_status(
    transaction_payload
):

    transaction_payload["status"] = "UNKNOWN"

    with pytest.raises(ValidationError):

        TransactionResponse(
            **transaction_payload
        )


def test_invalid_currency(
    transaction_payload
):

    transaction_payload["currency"] = "USD"

    with pytest.raises(ValidationError):

        TransactionResponse(
            **transaction_payload
        )


def test_sensitive_response_fields_excluded(
    transaction_payload
):

    transaction_payload.update({
        "initiated_by": uuid4(),
        "destination_account_id": uuid4(),
        "idempotency_key": uuid4(),
        "failure_code": "INTERNAL_ERROR"
    })

    transaction = SimpleNamespace(
        **transaction_payload
    )

    response = TransactionResponse.model_validate(
        transaction
    )

    assert set(response.model_dump()) == {
        "id",
        "source_account_id",
        "beneficiary_id",
        "amount",
        "currency",
        "status",
        "description",
        "created_at",
        "updated_at"
    }


def test_transaction_response_is_immutable(
    transaction_response
):

    with pytest.raises(ValidationError):

        transaction_response.status = (
            TransactionStatus.COMPLETED
        )


# --------------------------------------------------
# Transaction history pagination
# --------------------------------------------------

def test_transaction_list(
    transaction_response
):

    response = TransactionListResponse(
        transactions=(transaction_response,),
        total=1,
        limit=20,
        offset=0
    )

    assert len(response.transactions) == 1
    assert response.total == 1
    assert response.limit == 20
    assert response.offset == 0


def test_empty_transaction_list():

    response = TransactionListResponse(
        transactions=(),
        total=0,
        limit=20,
        offset=0
    )

    assert response.transactions == ()
    assert response.total == 0


def test_offset_beyond_total():

    response = TransactionListResponse(
        transactions=(),
        total=5,
        limit=20,
        offset=100
    )

    assert response.transactions == ()
    assert response.total == 5


@pytest.mark.parametrize(
    "field, value",
    [
        ("total", -1),
        ("limit", 0),
        ("limit", 101),
        ("offset", -1)
    ]
)
def test_invalid_pagination(
    field,
    value
):

    payload = {
        "transactions": (),
        "total": 0,
        "limit": 20,
        "offset": 0
    }

    payload[field] = value

    with pytest.raises(ValidationError):

        TransactionListResponse(
            **payload
        )


def test_transaction_count_exceeds_limit(
    transaction_response
):

    with pytest.raises(ValidationError):

        TransactionListResponse(
            transactions=(
                transaction_response,
                transaction_response
            ),
            total=2,
            limit=1,
            offset=0
        )


def test_inconsistent_transaction_total(
    transaction_response
):

    with pytest.raises(ValidationError):

        TransactionListResponse(
            transactions=(transaction_response,),
            total=0,
            limit=20,
            offset=0
        )


def test_incomplete_transaction_page():

    with pytest.raises(ValidationError):

        TransactionListResponse(
            transactions=(),
            total=5,
            limit=20,
            offset=0
        )