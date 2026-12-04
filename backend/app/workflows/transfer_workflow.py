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
from app.models import FraudAssessment

from app.core.exceptions import NotFoundException

from app.fraud.risk_policy import RiskPolicy

from app.schemas.confirmation import (
    TransactionSafetyContext,
)

from app.schemas.guardrail import (
    GuardrailDecision,
)

from app.schemas.transaction import TransferRequest
from app.services.guardrail_service import GuardrailService
from app.services.transfer_confirmation_service import (
    TransferConfirmationService,
)
from app.services.transfer_validation_service import (
    TransferValidationService,
)

from app.schemas.guardrail_audit import GuardrailAuditRecord
from app.services.guardrail_audit_service import GuardrailAuditService


class TransactionGuardrailRejected(ConflictException):
    """Carry safe evaluation evidence to the transaction owner."""

    def __init__(self, record: GuardrailAuditRecord):
        super().__init__("Transaction safety validation failed.")
        self.record = record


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
        
        self.risk_policy = RiskPolicy(config)
        self.confirmation = TransferConfirmationService(db)
        self.validation = TransferValidationService(db)
        self.guardrails = GuardrailService()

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
        
    def confirm_pending_transfer(
        self,
        *,
        user_id: UUID,
        transaction_id: UUID,
        confirmation_id: UUID,
        request_id: UUID | None = None,
    ) -> TransactionResponse:

        if not self.db.in_transaction():

            raise RuntimeError(
                "Confirmation workflow requires "
                "an active database transaction."
            )

        # 1. Lock authenticated customer and transaction.

        transaction = self.confirmation._lock_owned_transaction(
            user_id=user_id,
            transaction_id=transaction_id,
        )

        self.confirmation._validate_confirmable_status(
            transaction
        )

        # 2. Record explicit customer consent.
        # This change is not committed independently.

        evidence = self.confirmation.confirm_in_transaction(
            user_id=user_id,
            transaction_id=transaction_id,
            confirmation_id=confirmation_id,
        )

        # 3. Retrieve and lock the persisted fraud assessment.

        assessments = self.db.scalars(
            select(FraudAssessment)
            .where(
                FraudAssessment.transaction_id
                == transaction_id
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

        try:

            assessment_response = (
                FraudAssessmentService._build_response(
                    assessment
                )
            )

            risk_decision = self.risk_policy.decide(
                assessment_response
            )

        except (ValueError, TypeError) as exc:

            raise ConflictException(
                "Invalid fraud assessment."
            ) from exc

        # 4. Retrieve and lock existing review records.

        reviews = self.db.scalars(
            select(Review)
            .where(
                Review.transaction_id == transaction_id
            )
            .order_by(Review.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        ).all()

        requires_review = (
            risk_decision.requires_human_review
        )

        if requires_review:

            if (
                transaction.status
                != TransactionStatus.PENDING_REVIEW.value
            ):

                raise ConflictException(
                    "Invalid transaction review status."
                )

            if len(reviews) != 1:

                raise ConflictException(
                    "Exactly one pending review is required."
                )

            review = reviews[0]

            if (
                review.fraud_assessment_id != assessment.id
                or review.status != ReviewStatus.PENDING.value
                or review.reviewer_id is not None
                or review.reviewed_at is not None
                or review.decision_reason is not None
            ):

                raise ConflictException(
                    "Invalid pending review record."
                )

        else:

            if (
                transaction.status
                != TransactionStatus.PENDING.value
                or reviews
            ):

                raise ConflictException(
                    "Unexpected transaction review state."
                )

        # 5. Revalidate financial transaction details.

        request = TransferRequest(
            source_account_id=transaction.source_account_id,
            beneficiary_id=transaction.beneficiary_id,
            amount=transaction.amount,
            idempotency_key=transaction.idempotency_key,
            description=transaction.description,
        )

        validated = self.validation.validate(
            user_id=user_id,
            request=request,
            for_update=True,
        )

        if (
            validated.source_account_id
            != transaction.source_account_id

            or validated.destination_account_id
            != transaction.destination_account_id

            or validated.amount != transaction.amount

            or validated.currency != transaction.currency
        ):

            raise ConflictException(
                "Transaction details no longer match."
            )

        # 6. Build trusted transaction safety context.

        context = TransactionSafetyContext(
            authenticated_customer_id=user_id,

            transfer=self.confirmation._build_snapshot(
                transaction
            ),

            evaluated_at=self.confirmation._now(),

            ownership_verified=True,
            transaction_validated=True,
            fraud_validated=True,

            requires_human_review=requires_review,

            human_review_approved=False,

            confirmation=evidence,
        )

        # 7. Evaluate centralized transaction guardrails.

        evaluation = self.guardrails.evaluate_transaction(
            context
        )

        expected_decision = (
            GuardrailDecision.REQUIRE_HUMAN_REVIEW
            if requires_review
            else GuardrailDecision.ALLOW
        )

        record = GuardrailAuditService.build_record(
            evaluation,
            user_id=user_id,
            transaction_id=transaction_id,
            request_id=request_id,
        )

        if evaluation.decision != expected_decision:
            # The transaction owner must roll back before auditing.
            raise TransactionGuardrailRejected(record)

        # Mandatory audit shares the confirmation transaction.
        GuardrailAuditService.record_in_transaction(self.db, record)

        # 8. Consume customer confirmation atomically.

        consumed = self.confirmation.consume_in_transaction(
            user_id=user_id,
            transaction_id=transaction_id,
            confirmation_id=confirmation_id,
        )

        # 9. Approve low-risk transactions only.

        if not requires_review:

            transaction = self.transactions.update_status(
                transaction_id=transaction_id,
                target_status=TransactionStatus.APPROVED,
            )

        # Medium/high-risk transactions remain PENDING_REVIEW.

        # 10. Record confirmation acceptance.

        audit = AuditLog(
            user_id=user_id,
            transaction_id=transaction_id,
            request_id=request_id,

            action="TRANSFER_CONFIRMATION_ACCEPTED",

            entity_type="TRANSFER_CONFIRMATION",
            entity_id=consumed.confirmation_id,

            event_details={
                "category": "TRANSACTION_SAFETY",
                "policy_version": evaluation.policy_version,
                "decision": evaluation.decision.value,
                "requires_human_review": requires_review,
                "status": transaction.status,
            },
        )

        self.db.add(audit)
        self.db.flush()

        return TransactionResponse.model_validate(
            transaction
        )