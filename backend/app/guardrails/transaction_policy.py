from datetime import timedelta

from app.guardrails.config import (
    DEFAULT_GUARDRAIL_CONFIG,
    GuardrailConfig,
)
from app.schemas.confirmation import (
    TransactionSafetyContext,
)
from app.schemas.guardrail import (
    GuardrailCheckResult,
    GuardrailDecision,
    GuardrailEvaluationResult,
    GuardrailPolicyId,
    GuardrailReasonCode,
    GuardrailStage,
)


class TransactionSafetyPolicy:

    _DECISION_PRIORITY = {
        GuardrailDecision.ALLOW: 0,
        GuardrailDecision.REQUIRE_HUMAN_REVIEW: 1,
        GuardrailDecision.REQUIRE_CONFIRMATION: 2,
        GuardrailDecision.BLOCK: 3,
    }

    def __init__(
        self,
        config: GuardrailConfig = DEFAULT_GUARDRAIL_CONFIG,
    ) -> None:

        if not isinstance(config, GuardrailConfig):
            raise TypeError(
                "config must be a GuardrailConfig instance."
            )

        self.config = config

    def _result(
        self,
        policy_id: GuardrailPolicyId,
        decision: GuardrailDecision,
        reason: GuardrailReasonCode,
    ) -> GuardrailCheckResult:

        return GuardrailCheckResult(
            policy_id=policy_id,
            stage=GuardrailStage.TRANSACTION,
            decision=decision,
            reason_code=reason,
            policy_version=self.config.policy_version,
        )

    def _allow(
        self,
        policy_id: GuardrailPolicyId,
    ) -> GuardrailCheckResult:

        return self._result(
            policy_id,
            GuardrailDecision.ALLOW,
            GuardrailReasonCode.VALIDATION_PASSED,
        )

    def _block(
        self,
        policy_id: GuardrailPolicyId,
        reason: GuardrailReasonCode,
    ) -> GuardrailCheckResult:

        return self._result(
            policy_id,
            GuardrailDecision.BLOCK,
            reason,
        )

    def _evaluate_ownership(
        self,
        context: TransactionSafetyContext,
    ) -> GuardrailCheckResult:

        policy = GuardrailPolicyId.ACCOUNT_OWNERSHIP

        if (
            not context.ownership_verified
            or context.authenticated_customer_id
            != context.transfer.customer_id
        ):

            return self._block(
                policy,
                GuardrailReasonCode.UNAUTHORIZED_ACCESS,
            )

        return self._allow(policy)

    def _evaluate_confirmation(
        self,
        context: TransactionSafetyContext,
    ) -> GuardrailCheckResult:

        policy = GuardrailPolicyId.EXPLICIT_CONFIRMATION

        evidence = context.confirmation

        if evidence is None:

            return self._result(
                policy,
                GuardrailDecision.REQUIRE_CONFIRMATION,
                GuardrailReasonCode.CONFIRMATION_REQUIRED,
            )

        if evidence.transfer != context.transfer:

            return self._block(
                policy,
                GuardrailReasonCode.INVALID_CONFIRMATION,
            )

        maximum_ttl = timedelta(
            seconds=self.config.confirmation_ttl_seconds
        )

        if (
            evidence.expires_at - evidence.issued_at
            > maximum_ttl
        ):

            return self._block(
                policy,
                GuardrailReasonCode.INVALID_CONFIRMATION,
            )

        if (
            evidence.issued_at > context.evaluated_at
            or (
                evidence.confirmed_at is not None
                and evidence.confirmed_at
                > context.evaluated_at
            )
            or (
                evidence.consumed_at is not None
                and evidence.consumed_at
                > context.evaluated_at
            )
        ):

            return self._block(
                policy,
                GuardrailReasonCode.INVALID_CONFIRMATION,
            )

        if evidence.consumed_at is not None:

            return self._block(
                policy,
                GuardrailReasonCode.CONFIRMATION_REPLAYED,
            )

        if context.evaluated_at >= evidence.expires_at:

            return self._block(
                policy,
                GuardrailReasonCode.CONFIRMATION_EXPIRED,
            )

        if evidence.confirmed_at is None:

            return self._result(
                policy,
                GuardrailDecision.REQUIRE_CONFIRMATION,
                GuardrailReasonCode.CONFIRMATION_REQUIRED,
            )

        return self._allow(policy)

    def _evaluate_transaction(
        self,
        context: TransactionSafetyContext,
    ) -> GuardrailCheckResult:

        policy = GuardrailPolicyId.TRANSACTION_VALIDATION

        if not context.transaction_validated:

            return self._block(
                policy,
                GuardrailReasonCode.TRANSACTION_VALIDATION_FAILED,
            )

        return self._allow(policy)

    def _evaluate_fraud(
        self,
        context: TransactionSafetyContext,
    ) -> GuardrailCheckResult:

        policy = GuardrailPolicyId.FRAUD_PROTECTION

        if not context.fraud_validated:

            return self._block(
                policy,
                GuardrailReasonCode.FRAUD_VALIDATION_FAILED,
            )

        return self._allow(policy)

    def _evaluate_human_review(
        self,
        context: TransactionSafetyContext,
    ) -> GuardrailCheckResult:

        policy = GuardrailPolicyId.HUMAN_REVIEW

        if (
            not context.requires_human_review
            and context.human_review_approved
        ):

            return self._block(
                policy,
                GuardrailReasonCode.INVALID_HUMAN_REVIEW,
            )

        if (
            context.requires_human_review
            and not context.human_review_approved
        ):

            return self._result(
                policy,
                GuardrailDecision.REQUIRE_HUMAN_REVIEW,
                GuardrailReasonCode.HUMAN_REVIEW_REQUIRED,
            )

        return self._allow(policy)

    def evaluate(
        self,
        context: TransactionSafetyContext,
    ) -> GuardrailEvaluationResult:

        if not isinstance(
            context,
            TransactionSafetyContext,
        ):

            checks = (
                self._block(
                    GuardrailPolicyId.FAIL_CLOSED,
                    GuardrailReasonCode.GUARDRAIL_UNAVAILABLE,
                ),
            )

        else:

            checks = (
                self._evaluate_ownership(context),
                self._evaluate_confirmation(context),
                self._evaluate_transaction(context),
                self._evaluate_fraud(context),
                self._evaluate_human_review(context),
            )

        decision = max(
            (check.decision for check in checks),
            key=self._DECISION_PRIORITY.__getitem__,
        )

        return GuardrailEvaluationResult(
            stage=GuardrailStage.TRANSACTION,
            decision=decision,
            policy_version=self.config.policy_version,
            checks=checks,
        )