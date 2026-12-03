from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import select

from app.models import (
    FraudAssessment,
    Review,
    ReviewStatus,
    Transaction,
    TransactionStatus,
    User,
    UserRole
)

from app.repositories.transaction_repository import (
    TransactionRepository
)

from app.services.fraud_assessment_service import (
    FraudAssessmentService
)

from app.fraud.risk_policy import RiskPolicy


def approve_for_test(db, transaction_id):

    if not db.in_transaction():

        raise RuntimeError(
            "Test approval requires an active transaction."
        )

    transaction = db.get(Transaction, transaction_id)

    assessment = db.scalars(
        select(FraudAssessment).where(
            FraudAssessment.transaction_id == transaction_id
        )
    ).one_or_none()

    if assessment is None:

        FraudAssessmentService(db).assess_in_transaction(
            user_id=transaction.initiated_by,
            transaction_id=transaction_id
        )

        assessment = db.scalars(
            select(FraudAssessment).where(
                FraudAssessment.transaction_id == transaction_id
            )
        ).one()

    # Normalize the persisted timestamp to UTC
    # before performing strict schema validation.

    response = FraudAssessmentService._build_response(
        assessment
    )

    decision = RiskPolicy().decide(response)

    repository = TransactionRepository(db)

    if decision.requires_human_review:

        if transaction.status == TransactionStatus.PENDING.value:

            repository.update_status(
                transaction_id=transaction_id,
                target_status=TransactionStatus.PENDING_REVIEW
            )

        reviewer = User(
            full_name="Test Fraud Reviewer",
            email=f"{uuid4().hex}@example.com",
            password_hash="test-only-password-hash",
            role=UserRole.REVIEWER.value,
            is_active=True
        )

        db.add(reviewer)
        db.flush()

        review = db.scalars(
            select(Review).where(
                Review.transaction_id == transaction_id
            )
        ).one_or_none()

        if review is None:

            review = Review(
                transaction_id=transaction_id,
                fraud_assessment_id=assessment.id,
                status=ReviewStatus.PENDING.value
            )

            db.add(review)
            db.flush()

        review.reviewer_id = reviewer.id
        review.status = ReviewStatus.APPROVED.value
        review.decision_reason = "Approved for integration testing."
        review.reviewed_at = datetime.now(timezone.utc)

        db.flush()

    repository.update_status(
        transaction_id=transaction_id,
        target_status=TransactionStatus.APPROVED
    )