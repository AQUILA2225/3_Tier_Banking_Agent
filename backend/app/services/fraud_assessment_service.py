from dataclasses import dataclass
from datetime import timezone
from uuid import UUID

from sqlalchemy.orm import Session

from app.core.exceptions import (
    ConflictException,
    NotFoundException
)

from app.fraud.risk_config import (
    RiskConfig,
    DEFAULT_RISK_CONFIG
)

from app.fraud.risk_context import RiskContextBuilder

from app.fraud.risk_engine import RiskScoringEngine

from app.fraud.risk_policy import (
    RiskPolicy,
    RiskPolicyDecision
)

from app.models import (
    AuditLog,
    FraudAssessment,
    TransactionStatus
)

from app.repositories.account_repository import (
    AccountRepository
)

from app.repositories.transaction_repository import (
    TransactionRepository
)

from app.repositories.fraud_assessment_repository import (
    FraudAssessmentRepository
)

from app.schemas.fraud import (
    FraudAssessmentResponse
)

from app.services.transfer_validation_service import (
    TransferValidationService
)


# --------------------------------------------------
# Immutable fraud assessment outcome
# --------------------------------------------------

@dataclass(frozen=True, slots=True)
class FraudAssessmentOutcome:

    assessment: FraudAssessmentResponse

    decision: RiskPolicyDecision

    created: bool


# --------------------------------------------------
# Fraud assessment service
# --------------------------------------------------

class FraudAssessmentService:

    def __init__(
        self,
        db: Session,
        config: RiskConfig = DEFAULT_RISK_CONFIG
    ):

        if not isinstance(config, RiskConfig):

            raise TypeError(
                "A valid RiskConfig is required."
            )

        self.db = db

        self.config = config

        self.transactions = TransactionRepository(db)

        self.accounts = AccountRepository(db)

        self.assessments = FraudAssessmentRepository(db)

        self.validation = TransferValidationService(db)

        self.context_builder = RiskContextBuilder(
            db,
            config
        )

        self.engine = RiskScoringEngine(config)

        self.policy = RiskPolicy(config)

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
    # Record fraud assessment audit event
    # --------------------------------------------------

    def _record_audit(
        self,
        *,
        user_id: UUID,
        assessment: FraudAssessmentResponse,
        decision: RiskPolicyDecision,
        request_id: UUID | None = None
    ) -> None:

        audit = AuditLog(
            user_id=user_id,
            transaction_id=assessment.transaction_id,
            request_id=request_id,
            action="FRAUD_ASSESSMENT_CREATED",
            entity_type="FRAUD_ASSESSMENT",
            entity_id=assessment.id,
            event_details={
                "category": "FRAUD_DETECTION",
                "risk_score": assessment.risk_score,
                "risk_level": assessment.risk_level.value,
                "rule_version": assessment.rule_version,
                "decision": decision.decision.value,
                "requires_human_review": (
                    decision.requires_human_review
                ),
                "triggered_rules": [
                    factor.rule_id.value
                    for factor in assessment.risk_factors
                ]
            }
        )

        self.db.add(audit)

        self.db.flush()

    # --------------------------------------------------
    # Assess within caller-controlled transaction
    # --------------------------------------------------

    def assess_in_transaction(
        self,
        *,
        user_id: UUID,
        transaction_id: UUID,
        request_id: UUID | None = None
    ) -> FraudAssessmentOutcome:

        if not self.db.in_transaction():

            raise RuntimeError(
                "Fraud assessment requires an active "
                "database transaction."
            )

        # Lock customer first to maintain the established
        # banking workflow lock order.

        self.validation._validate_customer(
            user_id,
            for_update=True
        )

        # Lock the parent transaction before checking
        # for an existing fraud assessment.

        transaction = (
            self.transactions.get_by_id_and_user_id(
                transaction_id=transaction_id,
                user_id=user_id,
                for_update=True
            )
        )

        if transaction is None:

            raise NotFoundException(
                "Transaction not found."
            )

        # Only pending transactions are eligible
        # for this assessment operation.

        if transaction.status != TransactionStatus.PENDING.value:

            raise ConflictException(
                "Transaction is not eligible for fraud assessment."
            )

        # Detect ambiguous historical assessment state.

        assessment_count = (
            self.assessments.count_by_transaction_id(
                transaction.id
            )
        )

        if assessment_count > 1:

            raise ConflictException(
                "Multiple fraud assessments require reconciliation."
            )

        existing = (
            self.assessments.get_by_transaction_id(
                transaction.id
            )
        )

        if existing is not None:

            response = self._build_response(existing)

            decision = self.policy.decide(response)

            return FraudAssessmentOutcome(
                assessment=response,
                decision=decision,
                created=False
            )

        # Lock the source account to stabilize the
        # balance used during risk evaluation.

        source = self.accounts.get_by_id_and_user_id(
            account_id=transaction.source_account_id,
            user_id=user_id,
            for_update=True
        )

        if source is None:

            raise NotFoundException(
                "Source account not found."
            )

        # Build context using the active risk configuration.

        context = self.context_builder.build(
            user_id=user_id,
            transaction_id=transaction.id
        )

        # Evaluate all fraud detection rules.

        result = self.engine.evaluate(context)

        # Validate the assessment and determine policy action.

        decision = self.policy.decide(result)

        # Persist assessment without committing.

        persisted = self.assessments.create(
            transaction_id=transaction.id,
            result=result
        )

        response = self._build_response(persisted)

        # Record audit event in the same database transaction.

        self._record_audit(
            user_id=user_id,
            assessment=response,
            decision=decision,
            request_id=request_id
        )

        return FraudAssessmentOutcome(
            assessment=response,
            decision=decision,
            created=True
        )

    # --------------------------------------------------
    # Standalone atomic fraud assessment
    # --------------------------------------------------

    def assess(
        self,
        *,
        user_id: UUID,
        transaction_id: UUID,
        request_id: UUID | None = None
    ) -> FraudAssessmentOutcome:

        if self.db.in_transaction():

            raise RuntimeError(
                "Standalone fraud assessment requires "
                "a clean database session."
            )

        with self.db.begin():

            return self.assess_in_transaction(
                user_id=user_id,
                transaction_id=transaction_id,
                request_id=request_id
            )