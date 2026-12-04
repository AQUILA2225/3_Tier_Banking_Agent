from decimal import Decimal
from uuid import UUID

import pytest
from pydantic import ValidationError

from app.schemas.agent_tool import (
    GetAccountsArguments,
    GetAccountBalanceArguments,
    GetBeneficiariesArguments,
    GetTransactionHistoryArguments,
    GetTransactionStatusArguments,
    InitiateTransferArguments,
)


pytestmark = pytest.mark.unit


ACCOUNT_ID = "11111111-1111-4111-8111-111111111111"
BENEFICIARY_ID = "22222222-2222-4222-8222-222222222222"


def transfer_payload(**overrides):

    return {
        "source_account_id": ACCOUNT_ID,
        "beneficiary_id": BENEFICIARY_ID,
        "amount": "5000.50",
        **overrides,
    }


@pytest.mark.parametrize(
    "schema",
    [
        GetAccountsArguments,
        GetBeneficiariesArguments,
    ],
)
def test_empty_arguments_allowed(schema):

    assert schema.model_validate({}).model_dump() == {}


@pytest.mark.parametrize(
    "schema",
    [
        GetAccountsArguments,
        GetBeneficiariesArguments,
    ],
)
def test_unexpected_arguments_rejected(schema):

    with pytest.raises(ValidationError):
        schema.model_validate({"user_id": ACCOUNT_ID})


def test_account_balance_arguments():

    result = GetAccountBalanceArguments(
        account_id=ACCOUNT_ID
    )

    assert result.account_id == UUID(ACCOUNT_ID)


def test_transaction_status_arguments():

    result = GetTransactionStatusArguments(
        transaction_id=ACCOUNT_ID
    )

    assert result.transaction_id == UUID(ACCOUNT_ID)


@pytest.mark.parametrize(
    "value",
    [
        None,
        True,
        123,
        "",
        "invalid",
        "00000000-0000-0000-0000-000000000000",
        "AAAAAAAA-AAAA-4AAA-8AAA-AAAAAAAAAAAA",
        "11111111111141118111111111111111",
        " " + ACCOUNT_ID,
        UUID(ACCOUNT_ID),
    ],
)
def test_invalid_uuid_rejected(value):

    with pytest.raises(ValidationError):
        GetAccountBalanceArguments(account_id=value)


def test_default_pagination():

    result = GetTransactionHistoryArguments()

    assert result.limit == 20
    assert result.offset == 0


@pytest.mark.parametrize(
    "limit,offset",
    [
        (1, 0),
        (20, 100),
        (100, 10000),
    ],
)
def test_valid_pagination(limit, offset):

    result = GetTransactionHistoryArguments(
        limit=limit,
        offset=offset,
    )

    assert result.limit == limit
    assert result.offset == offset


@pytest.mark.parametrize(
    "payload",
    [
        {"limit": 0},
        {"limit": 101},
        {"limit": -1},
        {"limit": True},
        {"limit": "20"},
        {"limit": 20.0},
        {"offset": -1},
        {"offset": 10001},
        {"offset": False},
        {"offset": "0"},
    ],
)
def test_invalid_pagination(payload):

    with pytest.raises(ValidationError):
        GetTransactionHistoryArguments.model_validate(
            payload
        )


@pytest.mark.parametrize(
    "amount",
    [
        "0.01",
        "1",
        "5000",
        "5000.50",
        "9999999999999999.99",
    ],
)
def test_valid_transfer_amount(amount):

    result = InitiateTransferArguments.model_validate(
        transfer_payload(amount=amount)
    )

    assert result.amount == Decimal(amount)


@pytest.mark.parametrize(
    "amount",
    [
        None,
        True,
        False,
        5000,
        5000.50,
        Decimal("5000"),
        "",
        "0",
        "0.00",
        "-100",
        "+100",
        "1.001",
        "1e3",
        "NaN",
        "Infinity",
        "10000000000000000",
        "1,000",
        "₹5000",
        " 5000 ",
        "１２３４",
    ],
)
def test_invalid_transfer_amount(amount):

    with pytest.raises(ValidationError):

        InitiateTransferArguments.model_validate(
            transfer_payload(amount=amount)
        )


@pytest.mark.parametrize(
    "field,value",
    [
        ("user_id", ACCOUNT_ID),
        ("role", "ADMIN"),
        ("approved", True),
        ("confirmed", True),
        ("currency", "INR"),
        ("risk_score", 0),
        ("destination_account_id", ACCOUNT_ID),
        ("idempotency_key", ACCOUNT_ID),
        ("status", "APPROVED"),
    ],
)
def test_untrusted_financial_fields_rejected(
    field,
    value,
):

    with pytest.raises(ValidationError):

        InitiateTransferArguments.model_validate(
            transfer_payload(**{field: value})
        )


@pytest.mark.parametrize(
    "description",
    [
        "",
        "   ",
        "a" * 256,
        "Payment\x00",
        "Payment\nDetails",
        "Payment\tDetails",
        123,
        True,
    ],
)
def test_invalid_description(description):

    with pytest.raises(ValidationError):

        InitiateTransferArguments.model_validate(
            transfer_payload(
                description=description
            )
        )


@pytest.mark.parametrize(
    "description",
    [
        None,
        "Rent payment",
        "Family support",
        "a" * 255,
        "ಮನೆ ಬಾಡಿಗೆ",
    ],
)
def test_valid_description(description):

    result = InitiateTransferArguments.model_validate(
        transfer_payload(description=description)
    )

    assert result.description == description


@pytest.mark.parametrize(
    "field",
    [
        "source_account_id",
        "beneficiary_id",
        "amount",
    ],
)
def test_missing_required_argument(field):

    payload = transfer_payload()

    del payload[field]

    with pytest.raises(ValidationError):

        InitiateTransferArguments.model_validate(
            payload
        )


def test_arguments_are_immutable():

    result = InitiateTransferArguments.model_validate(
        transfer_payload()
    )

    with pytest.raises(ValidationError):

        result.amount = Decimal("10000")