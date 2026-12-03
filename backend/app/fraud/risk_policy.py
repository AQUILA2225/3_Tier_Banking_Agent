from dataclasses import dataclass
from enum import Enum

from app.fraud.risk_config import (
    RiskConfig,
    DEFAULT_RISK_CONFIG
)

from app.models import (
    RiskLevel,
    TransactionStatus
)

from app.schemas.fraud import (
    RiskRuleId,
    RiskAssessmentResult
)


# --------------------------------------------------
# Risk decision types
# --------------------------------------------------

class RiskDecision(str, Enum):

    CONTINUE_VALIDATION = "CONTINUE_VALIDATION"

    REQUIRE_HUMAN_REVIEW = "REQUIRE_HUMAN_REVIEW"


# --------------------------------------------------
# Immutable policy decision result
# --------------------------------------------------

@dataclass(frozen=True, slots=True)
class RiskPolicyDecision:

    decision: RiskDecision

    risk_score: int

    risk_level: RiskLevel

    rule_version: str

    requires_human_review: bool

    target_status: TransactionStatus


# --------------------------------------------------
# Invalid risk assessment exception
# --------------------------------------------------

class InvalidRiskAssessmentError(ValueError):

    pass


# --------------------------------------------------
# Centralized fraud risk policy
# --------------------------------------------------

class RiskPolicy:

    def __init__(
        self,
        config: RiskConfig = DEFAULT_RISK_CONFIG
    ):

        if not isinstance(config, RiskConfig):

            raise TypeError(
                "A valid RiskConfig is required."
            )

        self.config = config

    # --------------------------------------------------
    # Risk score classification
    # --------------------------------------------------

    def classify(self, score: int) -> RiskLevel:

        if (
            type(score) is not int
            or not 0 <= score <= self.config.max_risk_score
        ):

            raise InvalidRiskAssessmentError(
                "Invalid risk score."
            )

        if score >= self.config.high_risk_threshold:

            return RiskLevel.HIGH

        if score >= self.config.medium_risk_threshold:

            return RiskLevel.MEDIUM

        return RiskLevel.LOW

    # --------------------------------------------------
    # Configured risk rule weights
    # --------------------------------------------------

    def _get_rule_weights(
        self
    ) -> dict[RiskRuleId, int]:

        return {
            RiskRuleId.HIGH_TRANSACTION_AMOUNT:
                self.config.high_amount_points,

            RiskRuleId.VERY_HIGH_TRANSACTION_AMOUNT:
                self.config.very_high_amount_points,

            RiskRuleId.HIGH_BALANCE_UTILIZATION:
                self.config.balance_utilization_points,

            RiskRuleId.NEW_BENEFICIARY:
                self.config.new_beneficiary_points,

            RiskRuleId.HIGH_TRANSACTION_VELOCITY:
                self.config.velocity_points,

            RiskRuleId.HIGH_DAILY_FREQUENCY:
                self.config.daily_frequency_points,

            RiskRuleId.UNUSUAL_TRANSACTION_AMOUNT:
                self.config.unusual_amount_points,

            RiskRuleId.REPEATED_FAILED_TRANSFERS:
                self.config.failed_transfer_points,

            RiskRuleId.FIRST_TIME_RECIPIENT:
                self.config.first_time_recipient_points
        }

    # --------------------------------------------------
    # Validate assessment against active policy
    # --------------------------------------------------

    def validate_assessment(
        self,
        assessment: RiskAssessmentResult
    ) -> None:

        if not isinstance(
            assessment,
            RiskAssessmentResult
        ):

            raise TypeError(
                "A valid RiskAssessmentResult is required."
            )

        if (
            assessment.rule_version
            != self.config.rule_version
        ):

            raise InvalidRiskAssessmentError(
                "Fraud rule version does not match active policy."
            )

        weights = self._get_rule_weights()

        seen_rules: set[RiskRuleId] = set()

        for factor in assessment.risk_factors:

            if factor.rule_id in seen_rules:

                raise InvalidRiskAssessmentError(
                    "Duplicate risk rule detected."
                )

            seen_rules.add(factor.rule_id)

            expected_points = weights.get(
                factor.rule_id
            )

            if (
                expected_points is None
                or type(factor.points) is not int
                or factor.points != expected_points
            ):

                raise InvalidRiskAssessmentError(
                    "Risk factor weight does not match active policy."
                )

            if factor.name != factor.rule_id.name:

                raise InvalidRiskAssessmentError(
                    "Risk factor name does not match rule identifier."
                )

        if (
            RiskRuleId.HIGH_TRANSACTION_AMOUNT in seen_rules
            and
            RiskRuleId.VERY_HIGH_TRANSACTION_AMOUNT in seen_rules
        ):

            raise InvalidRiskAssessmentError(
                "Conflicting amount risk rules."
            )

        expected_score = min(
            self.config.max_risk_score,
            sum(
                factor.points
                for factor in assessment.risk_factors
            )
        )

        expected_level = self.classify(
            assessment.risk_score
        )

        if assessment.risk_score != expected_score:

            raise InvalidRiskAssessmentError(
                "Risk score does not match risk factors."
            )

        if assessment.risk_level != expected_level:

            raise InvalidRiskAssessmentError(
                "Risk classification does not match active policy."
            )

    # --------------------------------------------------
    # Determine safe transaction progression
    # --------------------------------------------------

    def decide(
        self,
        assessment: RiskAssessmentResult
    ) -> RiskPolicyDecision:

        self.validate_assessment(assessment)

        requires_review = assessment.risk_level in (
            RiskLevel.MEDIUM,
            RiskLevel.HIGH
        )

        return RiskPolicyDecision(
            decision=(
                RiskDecision.REQUIRE_HUMAN_REVIEW
                if requires_review
                else RiskDecision.CONTINUE_VALIDATION
            ),
            risk_score=assessment.risk_score,
            risk_level=assessment.risk_level,
            rule_version=assessment.rule_version,
            requires_human_review=requires_review,
            target_status=(
                TransactionStatus.PENDING_REVIEW
                if requires_review
                else TransactionStatus.PENDING
            )
        )