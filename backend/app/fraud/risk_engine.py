
from collections.abc import Callable

from app.fraud.risk_config import (
    RiskConfig,
    DEFAULT_RISK_CONFIG
)

from app.fraud.risk_policy import RiskPolicy

from app.fraud.risk_rules import (
    check_high_amount,
    check_very_high_amount,
    check_balance_utilization,
    check_new_beneficiary,
    check_transaction_velocity,
    check_daily_frequency,
    check_unusual_amount,
    check_failed_transfers,
    check_first_time_recipient
)

from app.models import RiskLevel

from app.schemas.fraud import (
    RiskContext,
    RiskFactor,
    RiskAssessmentResult
)


# --------------------------------------------------
# Fraud rule function contract
# --------------------------------------------------

RiskRule = Callable[
    [RiskContext, RiskConfig],
    RiskFactor | None
]


# --------------------------------------------------
# Registered fraud detection rules
# --------------------------------------------------

RISK_RULES: tuple[RiskRule, ...] = (
    check_high_amount,
    check_very_high_amount,
    check_balance_utilization,
    check_new_beneficiary,
    check_transaction_velocity,
    check_daily_frequency,
    check_unusual_amount,
    check_failed_transfers,
    check_first_time_recipient
)


# --------------------------------------------------
# Risk scoring engine
# --------------------------------------------------

class RiskScoringEngine:

    def __init__(
        self,
        config: RiskConfig = DEFAULT_RISK_CONFIG
    ):

        if not isinstance(config, RiskConfig):

            raise TypeError(
                "A valid RiskConfig is required."
            )

        self.config = config

        self.policy = RiskPolicy(config)

    # --------------------------------------------------
    # Evaluate registered fraud rules
    # --------------------------------------------------

    def _evaluate_rules(
        self,
        context: RiskContext
    ) -> tuple[RiskFactor, ...]:

        factors: list[RiskFactor] = []

        for rule in RISK_RULES:

            factor = rule(
                context,
                self.config
            )

            if factor is not None:

                if not isinstance(factor, RiskFactor):

                    raise TypeError(
                        "Fraud rule returned an invalid risk factor."
                    )

                factors.append(factor)

        return tuple(factors)

    # --------------------------------------------------
    # Calculate capped risk score
    # --------------------------------------------------

    def _calculate_score(
        self,
        factors: tuple[RiskFactor, ...]
    ) -> int:

        total_score = sum(
            factor.points
            for factor in factors
        )

        return min(
            total_score,
            self.config.max_risk_score
        )

    # --------------------------------------------------
    # Classify calculated risk score
    # --------------------------------------------------

    def _classify_score(
        self,
        score: int
    ) -> RiskLevel:

        return self.policy.classify(score)

    # --------------------------------------------------
    # Perform complete risk evaluation
    # --------------------------------------------------

    def evaluate(
        self,
        context: RiskContext
    ) -> RiskAssessmentResult:

        if not isinstance(context, RiskContext):

            raise TypeError(
                "A valid RiskContext is required."
            )

        factors = self._evaluate_rules(context)

        score = self._calculate_score(factors)

        level = self._classify_score(score)

        assessment = RiskAssessmentResult(
            risk_score=score,
            risk_level=level,
            risk_factors=factors,
            rule_version=self.config.rule_version
        )

        self.policy.validate_assessment(assessment)

        return assessment
