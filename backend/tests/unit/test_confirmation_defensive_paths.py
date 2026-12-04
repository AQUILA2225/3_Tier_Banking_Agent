
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import Mock, patch
from uuid import uuid4

import pytest

from app.core.exceptions import ConflictException

from app.services.transfer_confirmation_service import (
    TransferConfirmationService,
)

from tests.unit.test_guardrail_service import (
    make_transaction_context,
)


pytestmark = pytest.mark.unit


@pytest.fixture
def service():
    db = Mock()
    db.in_transaction.return_value = True

    return TransferConfirmationService(db)


def test_naive_confirmation_timestamp_rejected(service):
    with pytest.raises(
        ValueError,
        match="Timestamp must be timezone-aware",
    ):
        service._to_utc(
            datetime(2026, 12, 4, 12, 0)
        )


@pytest.mark.parametrize(
    "attack,expected_message",
    [
        (
            "unapproved_transaction",
            "Transaction is not approved for execution",
        ),
        (
            "invalid_persisted_evidence",
            "Invalid persisted confirmation evidence",
        ),
        (
            "excessive_validity",
            "Invalid confirmation validity period",
        ),
        (
            "missing_confirmed_at",
            "Incomplete customer confirmation evidence",
        ),
        (
            "missing_consumed_at",
            "Incomplete customer confirmation evidence",
        ),
        (
            "invalid_lifecycle",
            "Invalid confirmation lifecycle",
        ),
        (
            "missing_latest_confirmation",
            "Conflicting confirmation evidence",
        ),
        (
            "different_latest_confirmation",
            "Conflicting confirmation evidence",
        ),
    ],
)
def test_invalid_execution_confirmation_rejected(
    service,
    attack,
    expected_message,
):
    context = make_transaction_context()

    evidence = context.confirmation.model_copy(
        update={
            "consumed_at": context.evaluated_at
        }
    )

    transaction = SimpleNamespace(
        status="APPROVED"
    )

    latest = SimpleNamespace(
        id=evidence.confirmation_id
    )

    if attack == "unapproved_transaction":
        transaction.status = "PENDING"

    elif attack == "excessive_validity":
        evidence = evidence.model_copy(
            update={
                "expires_at": (
                    evidence.issued_at
                    + timedelta(
                        seconds=(
                            service.config
                            .confirmation_ttl_seconds + 1
                        )
                    )
                )
            }
        )

    elif attack == "missing_confirmed_at":
        evidence = evidence.model_copy(
            update={"confirmed_at": None}
        )

    elif attack == "missing_consumed_at":
        evidence = evidence.model_copy(
            update={"consumed_at": None}
        )

    elif attack == "invalid_lifecycle":
        evidence = evidence.model_copy(
            update={
                "consumed_at": (
                    evidence.confirmed_at
                    - timedelta(seconds=1)
                )
            }
        )

    elif attack == "missing_latest_confirmation":
        latest = None

    elif attack == "different_latest_confirmation":
        latest = SimpleNamespace(id=uuid4())

    with (
        patch.object(
            service,
            "_lock_owned_transaction",
            return_value=transaction,
        ),
        patch.object(
            service.confirmations,
            "get_consumed",
            return_value=Mock(),
        ),
        patch.object(
            service,
            "_build_evidence",
            return_value=evidence,
        ) as builder,
        patch.object(
            service,
            "_build_snapshot",
            return_value=context.transfer,
        ),
        patch.object(
            service,
            "_now",
            return_value=context.evaluated_at,
        ),
        patch.object(
            service.confirmations,
            "get_latest",
            return_value=latest,
        ),
    ):
        if attack == "invalid_persisted_evidence":
            builder.side_effect = ValueError(
                "Invalid synthetic evidence"
            )

        with pytest.raises(
            ConflictException,
            match=expected_message,
        ):
            service.verify_consumed_in_transaction(
                user_id=context.transfer.customer_id,
                transaction_id=context.transfer.transaction_id,
            )
