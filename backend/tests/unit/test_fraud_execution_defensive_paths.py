
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import Mock, patch
from uuid import uuid4

import pytest

from app.core.exceptions import ConflictException
from app.fraud.execution_guard import FraudExecutionGuard


pytestmark = pytest.mark.unit


@pytest.fixture
def db():
    session = Mock()
    session.in_transaction.return_value = True
    return session


@pytest.fixture
def guard(db):
    return FraudExecutionGuard(db)


@pytest.fixture
def records():
    now = datetime.now(timezone.utc)

    transaction = SimpleNamespace(
        id=uuid4(),
        initiated_by=uuid4(),
    )

    assessment = SimpleNamespace(
        id=uuid4(),
        created_at=now - timedelta(minutes=2),
    )

    review = SimpleNamespace(
        fraud_assessment_id=assessment.id,
        status="APPROVED",
        reviewer_id=uuid4(),
        decision_reason="Verified test transfer",
        created_at=now - timedelta(minutes=1),
        reviewed_at=now,
    )

    return transaction, assessment, review


def test_active_transaction_is_mandatory(
    guard,
    db,
    records,
):
    transaction, _, _ = records

    db.in_transaction.return_value = False

    with pytest.raises(
        RuntimeError,
        match="active database transaction",
    ):
        guard.validate(transaction)

    db.scalars.assert_not_called()


def test_naive_assessment_timestamp_rejected(
    guard,
    db,
    records,
):
    transaction, assessment, _ = records

    assessment.created_at = datetime(
        2026, 12, 4, 12, 0
    )

    db.scalars.return_value.all.return_value = [
        assessment
    ]

    with pytest.raises(
        ConflictException,
        match="Fraud assessment is invalid or outdated",
    ):
        guard.validate(transaction)

    assert db.scalars.call_count == 1
    db.scalar.assert_not_called()


@pytest.mark.parametrize(
    "attack,requires_review,expected_message",
    [
        (
            "unexpected_review",
            False,
            "Unexpected fraud review records",
        ),
        (
            "mismatched_assessment",
            True,
            "Review does not match fraud assessment",
        ),
        (
            "missing_reviewer",
            True,
            "Invalid human review decision",
        ),
        (
            "missing_review_timestamp",
            True,
            "Invalid human review decision",
        ),
        (
            "missing_reason",
            True,
            "Invalid human review decision",
        ),
        (
            "blank_reason",
            True,
            "Invalid human review decision",
        ),
        (
            "review_before_creation",
            True,
            "Invalid human review timestamp",
        ),
        (
            "review_before_assessment",
            True,
            "Invalid human review timestamp",
        ),
    ],
)
def test_invalid_review_metadata_rejected(
    guard,
    db,
    records,
    attack,
    requires_review,
    expected_message,
):
    transaction, assessment, review = records

    if attack == "mismatched_assessment":
        review.fraud_assessment_id = uuid4()

    elif attack == "missing_reviewer":
        review.reviewer_id = None

    elif attack == "missing_review_timestamp":
        review.reviewed_at = None

    elif attack == "missing_reason":
        review.decision_reason = None

    elif attack == "blank_reason":
        review.decision_reason = "   "

    elif attack == "review_before_creation":
        review.reviewed_at = (
            review.created_at - timedelta(seconds=1)
        )

    elif attack == "review_before_assessment":
        review.created_at = (
            assessment.created_at - timedelta(minutes=2)
        )

        review.reviewed_at = (
            assessment.created_at - timedelta(minutes=1)
        )

    db.scalars.side_effect = [
        Mock(**{"all.return_value": [assessment]}),
        Mock(**{"all.return_value": [review]}),
    ]

    with (
        patch.object(guard, "_build_response"),
        patch.object(
            guard.policy,
            "decide",
            return_value=SimpleNamespace(
                requires_human_review=requires_review
            ),
        ),
    ):
        with pytest.raises(
            ConflictException,
            match=expected_message,
        ):
            guard.validate(transaction)

    db.scalar.assert_not_called()
