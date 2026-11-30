from datetime import datetime, timezone
from decimal import Decimal
from uuid import uuid4

import pytest

from pydantic import ValidationError

from app.models import (
    Account,
    AccountType,
    AccountStatus
)

from app.schemas.account import (
    AccountResponse,
    AccountBalanceResponse,
    AccountListResponse
)


pytestmark = pytest.mark.unit


@pytest.fixture
def account_data():

    now = datetime.now(timezone.utc)

    return {
        "id": uuid4(),
        "account_number": "100000000001",
        "account_type": AccountType.SAVINGS.value,
        "balance": Decimal("100000.00"),
        "currency": "INR",
        "status": AccountStatus.ACTIVE.value,
        "created_at": now,
        "updated_at": now
    }


# --------------------------------------------------
# Valid account responses
# --------------------------------------------------

def test_valid_account_response(account_data):

    response = AccountResponse(**account_data)

    assert response.id == account_data["id"]

    assert response.account_number == "100000000001"

    assert response.balance == Decimal("100000.00")

    assert response.account_type == AccountType.SAVINGS

    assert response.status == AccountStatus.ACTIVE

    assert response.currency == "INR"


@pytest.mark.parametrize(
    "account_type",
    ["SAVINGS", "CURRENT"]
)
def test_supported_account_types(
    account_data,
    account_type
):

    account_data["account_type"] = account_type

    response = AccountResponse(**account_data)

    assert response.account_type.value == account_type


@pytest.mark.parametrize(
    "account_status",
    ["ACTIVE", "FROZEN", "CLOSED"]
)
def test_supported_account_statuses(
    account_data,
    account_status
):

    account_data["status"] = account_status

    response = AccountResponse(**account_data)

    assert response.status.value == account_status


# --------------------------------------------------
# Monetary precision validation
# --------------------------------------------------

@pytest.mark.parametrize(
    "balance, expected",
    [
        (Decimal("0"), Decimal("0.00")),
        (Decimal("100"), Decimal("100.00")),
        ("100.5", Decimal("100.50")),
        (100, Decimal("100.00")),
        (
            Decimal("9999999999999999.99"),
            Decimal("9999999999999999.99")
        )
    ]
)
def test_valid_balance_values(
    account_data,
    balance,
    expected
):

    account_data["balance"] = balance

    response = AccountResponse(**account_data)

    assert response.balance == expected

    assert response.balance.as_tuple().exponent == -2


@pytest.mark.parametrize(
    "balance",
    [
        Decimal("-0.01"),
        Decimal("100.123"),
        Decimal("10000000000000000.00"),
        Decimal("NaN"),
        Decimal("Infinity"),
        Decimal("-Infinity"),
        100.50,
        True,
        "invalid",
        None
    ]
)
def test_invalid_balance_values(
    account_data,
    balance
):

    account_data["balance"] = balance

    with pytest.raises(ValidationError):

        AccountResponse(**account_data)


# --------------------------------------------------
# Account number validation
# --------------------------------------------------

@pytest.mark.parametrize(
    "account_number",
    [
        "",
        "123456789012345678901",
        "ABC123456",
        "1000-0001",
        "1000 0001"
    ]
)
def test_invalid_account_numbers(
    account_data,
    account_number
):

    account_data["account_number"] = account_number

    with pytest.raises(ValidationError):

        AccountResponse(**account_data)


# --------------------------------------------------
# Invalid account attributes
# --------------------------------------------------

def test_invalid_account_type(account_data):

    account_data["account_type"] = "INVALID"

    with pytest.raises(ValidationError):

        AccountResponse(**account_data)


def test_invalid_account_status(account_data):

    account_data["status"] = "INVALID"

    with pytest.raises(ValidationError):

        AccountResponse(**account_data)


def test_invalid_currency(account_data):

    account_data["currency"] = "USD"

    with pytest.raises(ValidationError):

        AccountResponse(**account_data)


def test_invalid_account_id(account_data):

    account_data["id"] = "invalid-uuid"

    with pytest.raises(ValidationError):

        AccountResponse(**account_data)


# --------------------------------------------------
# ORM serialization
# --------------------------------------------------

def test_account_response_from_orm(account_data):

    account = Account(
        user_id=uuid4(),
        **account_data
    )

    response = AccountResponse.model_validate(
        account
    )

    assert response.id == account.id

    assert response.balance == account.balance

    assert response.account_number == (
        account.account_number
    )


def test_sensitive_fields_excluded(account_data):

    account = Account(
        user_id=uuid4(),
        **account_data
    )

    response = AccountResponse.model_validate(
        account
    )

    data = response.model_dump()

    assert "user_id" not in data

    assert "user" not in data

    assert "password_hash" not in data


def test_decimal_json_serialization(account_data):

    response = AccountResponse(**account_data)

    data = response.model_dump(mode="json")

    assert data["balance"] == "100000.00"

    assert isinstance(data["balance"], str)


def test_account_response_is_immutable(account_data):

    response = AccountResponse(**account_data)

    with pytest.raises(ValidationError):

        response.balance = Decimal("500.00")


# --------------------------------------------------
# Account balance response
# --------------------------------------------------

def test_account_balance_response(account_data):

    account = Account(
        user_id=uuid4(),
        **account_data
    )

    response = AccountBalanceResponse.model_validate(
        account
    )

    assert response.id == account.id

    assert response.balance == Decimal("100000.00")

    assert response.currency == "INR"


def test_balance_response_excludes_timestamps(
    account_data
):

    response = AccountBalanceResponse(**account_data)

    data = response.model_dump()

    assert "created_at" not in data

    assert "updated_at" not in data


# --------------------------------------------------
# Account collection response
# --------------------------------------------------

def test_account_list_response(account_data):

    account = AccountResponse(**account_data)

    response = AccountListResponse(
        accounts=[account]
    )

    assert response.total == 1

    assert response.accounts[0] == account

    assert isinstance(response.accounts, tuple)


def test_empty_account_list():

    response = AccountListResponse(
        accounts=[]
    )

    assert response.total == 0

    assert response.accounts == ()

    assert response.model_dump(mode="json") == {
        "accounts": []
    }


def test_account_list_json_serialization(account_data):

    account = AccountResponse(**account_data)

    response = AccountListResponse(
        accounts=[account]
    )

    data = response.model_dump(mode="json")

    assert len(data["accounts"]) == 1

    assert data["accounts"][0]["balance"] == (
        "100000.00"
    )

def test_account_list_is_immutable(account_data):

    account = AccountResponse(**account_data)

    response = AccountListResponse(
        accounts=[account]
    )

    with pytest.raises(ValidationError):

        response.accounts = ()