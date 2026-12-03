from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.exceptions import ConflictException

from app.fraud.risk_config import (
    RiskConfig,
    DEFAULT_RISK_CONFIG
)

from app.models import (
    AuditLog,
    Review,
    ReviewStatus,
    TransactionStatus
)

from app.repositories.transaction_repository import (
    TransactionRepository
)

from app.schemas.transaction import TransactionResponse

from app.services.fraud_assessment_service import (
    FraudAssessmentService
)


class TransferWorkflow:

    def __init__(
        self,
        db: Session,
        config: RiskConfig = DEFAULT_RISK_CONFIG
    ):

        self.db = db

        self.transactions = TransactionRepository(db)

        self.fraud = FraudAssessmentService(
            db,
            config
        )

    def process_pending_transfer(
        self,
        *,
        user_id: UUID,
        transaction_id: UUID,
        request_id: UUID | None = None
    ) -> TransactionResponse:

        if not self.db.in_transaction():

            raise RuntimeError(
                "Transfer workflow requires an active "
                "database transaction."
            )

        outcome = self.fraud.assess_in_transaction(
            user_id=user_id,
            transaction_id=transaction_id,
            request_id=request_id
        )

        # Do not use a previously committed assessment
        # to make a new workflow decision.

        if not outcome.created:

            raise ConflictException(
                "Existing fraud assessment requires reconciliation."
            )

        # Low risk does not mean approved.

        if not outcome.decision.requires_human_review:

            transaction = self.transactions.get_by_id_and_user_id(
                transaction_id=transaction_id,
                user_id=user_id,
                for_update=True
            )

            return TransactionResponse.model_validate(
                transaction
            )

        # Prevent conflicting review records.

        existing_review = self.db.scalar(
            select(Review.id)
            .where(
                Review.transaction_id == transaction_id
            )
            .limit(1)
        )

        if existing_review is not None:

            raise ConflictException(
                "Transaction already has a review record."
            )

        # Route medium and high risk transfers
        # to mandatory human review.

        transaction = self.transactions.update_status(
            transaction_id=transaction_id,
            target_status=TransactionStatus.PENDING_REVIEW
        )

        review = Review(
            transaction_id=transaction_id,
            fraud_assessment_id=outcome.assessment.id,
            reviewer_id=None,
            status=ReviewStatus.PENDING.value,
            decision_reason=None,
            reviewed_at=None
        )

        self.db.add(review)
        self.db.flush()

        # Record review routing in the same transaction.

        audit = AuditLog(
            user_id=user_id,
            transaction_id=transaction_id,
            request_id=request_id,
            action="TRANSFER_REVIEW_REQUIRED",
            entity_type="REVIEW",
            entity_id=review.id,
            event_details={
                "category": "FRAUD_DETECTION",
                "fraud_assessment_id": str(
                    outcome.assessment.id
                ),
                "risk_score": outcome.assessment.risk_score,
                "risk_level": outcome.assessment.risk_level.value,
                "rule_version": outcome.assessment.rule_version,
                "status": TransactionStatus.PENDING_REVIEW.value
            }
        )

        self.db.add(audit)
        self.db.flush()

        return TransactionResponse.model_validate(
            transaction
        )