from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from pydantic import ValidationError

from app.schemas.confirmation import (
    ConfirmationEvidence,
    TransactionSafetyContext,
    TransferSnapshot,
)


pytestmark = pytest.mark.unit

NOW = datetime(
    2026, 1, 1, 12, 0,
    tzinfo=timezone.utc,
)


def snapshot_payload(**overrides):

    return {
        "customer_id": uuid4(),
        "transaction_id": uuid4(),
        "source_account_id": uuid4(),
        "beneficiary_id": uuid4(),
        "destination_account_id": uuid4(),
        "amount": Decimal("5000.50"),
        "currency": "INR",
        **overrides,
    }


def evidence_payload(**overrides):

    return {
        "confirmation_id": uuid4(),
        "transfer": TransferSnapshot(
            **snapshot_payload()
        ),
        "issued_at": NOW,
        "expires_at": NOW + timedelta(seconds=300),
        **overrides,
    }


def test_valid_transfer_snapshot():

    result = TransferSnapshot(
        **snapshot_payload()
    )

    assert result.amount == Decimal("5000.50")
    assert result.currency == "INR"


@pytest.mark.parametrize(
    "amount",
    [
        Decimal("0.01"),
        Decimal("1"),
        Decimal("9999999999999999.99"),
    ],
)
def test_valid_amount(amount):

    result = TransferSnapshot(
        **snapshot_payload(amount=amount)
    )

    assert result.amount == amount


@pytest.mark.parametrize(
    "amount",
    [
        Decimal("0"),
        Decimal("-1"),
        Decimal("1.001"),
        Decimal("10000000000000000"),
        Decimal("NaN"),
        Decimal("Infinity"),
        "5000",
        5000,
        5000.50,
        True,
        None,
    ],
)
def test_invalid_amount(amount):

    with pytest.raises(ValidationError):

        TransferSnapshot(
            **snapshot_payload(amount=amount)
        )


@pytest.mark.parametrize(
    "field",
    [
        "customer_id",
        "transaction_id",
        "source_account_id",
        "beneficiary_id",
        "destination_account_id",
    ],
)
def test_nil_uuid_rejected(field):

    with pytest.raises(ValidationError):

        TransferSnapshot(
            **snapshot_payload(
                **{field: UUID(int=0)}
            )
        )


@pytest.mark.parametrize(
    "currency",
    ["USD", "EUR", "inr", "", None],
)
def test_invalid_currency(currency):

    with pytest.raises(ValidationError):

        TransferSnapshot(
            **snapshot_payload(currency=currency)
        )


def test_same_account_rejected():

    account_id = uuid4()

    with pytest.raises(ValidationError):

        TransferSnapshot(
            **snapshot_payload(
                source_account_id=account_id,
                destination_account_id=account_id,
            )
        )


@pytest.mark.parametrize(
    "description",
    [
        "",
        " ",
        " Payment",
        "Payment ",
        "Payment\nDetails",
        "Payment\x00",
        "a" * 256,
        123,
    ],
)
def test_invalid_description(description):

    with pytest.raises(ValidationError):

        TransferSnapshot(
            **snapshot_payload(
                description=description
            )
        )


def test_valid_pending_confirmation():

    result = ConfirmationEvidence(
        **evidence_payload()
    )

    assert result.confirmed_at is None
    assert result.consumed_at is None


def test_valid_confirmed_evidence():

    result = ConfirmationEvidence(
        **evidence_payload(
            confirmed_at=NOW + timedelta(seconds=10)
        )
    )

    assert result.confirmed_at is not None
    assert result.consumed_at is None


def test_valid_consumed_evidence():

    result = ConfirmationEvidence(
        **evidence_payload(
            confirmed_at=NOW + timedelta(seconds=10),
            consumed_at=NOW + timedelta(seconds=20),
        )
    )

    assert result.consumed_at is not None


@pytest.mark.parametrize(
    "field",
    [
        "issued_at",
        "expires_at",
        "confirmed_at",
        "consumed_at",
    ],
)
@pytest.mark.parametrize(
    "timestamp",
    [
        NOW.replace(tzinfo=None),
        NOW.astimezone(
            timezone(timedelta(hours=5, minutes=30))
        ),
    ],
)
def test_invalid_timezone(field, timestamp):

    with pytest.raises(ValidationError):

        ConfirmationEvidence(
            **evidence_payload(
                **{field: timestamp}
            )
        )


@pytest.mark.parametrize(
    "overrides",
    [
        {"expires_at": NOW},
        {"expires_at": NOW - timedelta(seconds=1)},
        {"confirmed_at": NOW - timedelta(seconds=1)},
        {"confirmed_at": NOW + timedelta(seconds=300)},
        {"consumed_at": NOW + timedelta(seconds=20)},
        {
            "confirmed_at": NOW + timedelta(seconds=20),
            "consumed_at": NOW + timedelta(seconds=10),
        },
        {
            "confirmed_at": NOW + timedelta(seconds=10),
            "consumed_at": NOW + timedelta(seconds=300),
        },
    ],
)
def test_invalid_confirmation_lifecycle(overrides):

    with pytest.raises(ValidationError):

        ConfirmationEvidence(
            **evidence_payload(**overrides)
        )


def test_nil_confirmation_id():

    with pytest.raises(ValidationError):

        ConfirmationEvidence(
            **evidence_payload(
                confirmation_id=UUID(int=0)
            )
        )


def test_snapshot_is_immutable():

    snapshot = TransferSnapshot(
        **snapshot_payload()
    )

    with pytest.raises(ValidationError):

        snapshot.amount = Decimal("10000")


def test_evidence_is_immutable():

    evidence = ConfirmationEvidence(
        **evidence_payload()
    )

    with pytest.raises(ValidationError):

        evidence.confirmed_at = NOW


def test_unexpected_confirmation_field():

    with pytest.raises(ValidationError):

        ConfirmationEvidence(
            **evidence_payload(approved=True)
        )


@pytest.mark.parametrize(
    "field",
    [
        "ownership_verified",
        "transaction_validated",
        "fraud_validated",
        "requires_human_review",
        "human_review_approved",
    ],
)
@pytest.mark.parametrize(
    "value",
    [1, "true", None],
)
def test_context_requires_strict_booleans(field, value):

    transfer = TransferSnapshot(
        **snapshot_payload()
    )

    payload = {
        "authenticated_customer_id": transfer.customer_id,
        "transfer": transfer,
        "evaluated_at": NOW,
        "ownership_verified": True,
        "transaction_validated": True,
        "fraud_validated": True,
        "requires_human_review": False,
        "human_review_approved": False,
    }

    payload[field] = value

    with pytest.raises(ValidationError):

        TransactionSafetyContext(**payload)