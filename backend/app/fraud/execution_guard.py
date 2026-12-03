from datetime import timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.exceptions import ConflictException

from app.fraud.risk_policy import RiskPolicy

from app.models import (
    FraudAssessment,
    Review,
    ReviewStatus,
    Transaction,
    User,
    UserRole
)

from app.schemas.fraud import FraudAssessmentResponse


class FraudExecutionGuard:

    def __init__(self, db: Session):

        self.db = db
        self.policy = RiskPolicy()

    # --------------------------------------------------
    # Convert persisted assessment to validated schema
    # --------------------------------------------------

    @staticmethod
    def _build_response(
        assessment: FraudAssessment
    ) -> FraudAssessmentResponse:

        if assessment.created_at.utcoffset() is None:

            raise ValueError(
                "Assessment timestamp must be timezone-aware."
            )

        return FraudAssessmentResponse.model_validate({
            "id": assessment.id,
            "transaction_id": assessment.transaction_id,
            "risk_score": assessment.risk_score,
            "risk_level": assessment.risk_level,
            "risk_factors": assessment.risk_factors,
            "rule_version": assessment.rule_version,
            "created_at": assessment.created_at.astimezone(
                timezone.utc
            )
        })

    # --------------------------------------------------
    # Validate fraud assessment before transfer execution
    # --------------------------------------------------

    def validate(self, transaction: Transaction) -> None:

        if not self.db.in_transaction():

            raise RuntimeError(
                "Fraud execution guard requires "
                "an active database transaction."
            )

        # 1. Retrieve and lock persisted assessments.

        assessments = self.db.scalars(
            select(FraudAssessment)
            .where(
                FraudAssessment.transaction_id
                == transaction.id
            )
            .order_by(FraudAssessment.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        ).all()

        if len(assessments) != 1:

            raise ConflictException(
                "Exactly one fraud assessment is required."
            )

        assessment = assessments[0]

        # 2. Normalize the timestamp and validate the
        # assessment against the active fraud policy.

        try:

            response = self._build_response(assessment)

            decision = self.policy.decide(response)

        except (ValueError, TypeError) as exc:

            raise ConflictException(
                "Fraud assessment is invalid or outdated."
            ) from exc

        # 3. Retrieve and lock associated reviews.

        reviews = self.db.scalars(
            select(Review)
            .where(
                Review.transaction_id == transaction.id
            )
            .order_by(Review.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        ).all()

        # 4. Low-risk transactions must not have
        # conflicting review records.

        if not decision.requires_human_review:

            if reviews:

                raise ConflictException(
                    "Unexpected fraud review records."
                )

            return

        # 5. Medium/high-risk transactions require
        # exactly one approved review.

        if len(reviews) != 1:

            raise ConflictException(
                "Exactly one human review is required."
            )

        review = reviews[0]

        if review.fraud_assessment_id != assessment.id:

            raise ConflictException(
                "Review does not match fraud assessment."
            )

        if review.status != ReviewStatus.APPROVED.value:

            raise ConflictException(
                "Human review approval is required."
            )

        # 6. Validate review decision metadata.

        if (
            review.reviewer_id is None
            or review.reviewed_at is None
            or not review.decision_reason
            or not review.decision_reason.strip()
        ):

            raise ConflictException(
                "Invalid human review decision."
            )

        if (
            review.reviewed_at < review.created_at
            or review.reviewed_at < assessment.created_at
        ):

            raise ConflictException(
                "Invalid human review timestamp."
            )

        # 7. Validate reviewer authorization.

        reviewer = self.db.scalar(
            select(User)
            .where(User.id == review.reviewer_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )

        if (
            reviewer is None
            or not reviewer.is_active
            or reviewer.role != UserRole.REVIEWER.value
            or reviewer.password_hash == "!LOGIN_DISABLED"
            or reviewer.id == transaction.initiated_by
        ):

            raise ConflictException(
                "Human reviewer is not authorized."
            )