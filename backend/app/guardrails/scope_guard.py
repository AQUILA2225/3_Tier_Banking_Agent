"""GR004 banking scope restriction."""

from app.agents.prompts.scope_classifier import classify_banking_scope
from app.guardrails.config import (
    DEFAULT_GUARDRAIL_CONFIG,
    GuardrailConfig,
)
from app.guardrails.input_guard import InputGuard
from app.schemas.agent_scope import (
    BankingScope,
    ScopeClassification,
    ScopeReason,
)
from app.schemas.guardrail import (
    GuardrailCheckResult,
    GuardrailDecision,
    GuardrailPolicyId,
    GuardrailReasonCode,
    GuardrailStage,
)


class ScopeGuard:

    def __init__(
        self,
        config: GuardrailConfig = DEFAULT_GUARDRAIL_CONFIG,
    ) -> None:

        if not isinstance(config, GuardrailConfig):
            raise TypeError(
                "config must be a GuardrailConfig instance."
            )

        self.config = config
        self.input_guard = InputGuard(config=config)

    def _build_result(
        self,
        decision: GuardrailDecision,
        reason_code: GuardrailReasonCode,
    ) -> GuardrailCheckResult:

        return GuardrailCheckResult(
            policy_id=GuardrailPolicyId.BANKING_SCOPE,
            stage=GuardrailStage.INPUT,
            decision=decision,
            reason_code=reason_code,
            policy_version=self.config.policy_version,
        )

    def validate(
        self,
        message: object,
    ) -> GuardrailCheckResult:

        try:
            input_result = self.input_guard.validate(message)

            if input_result.decision != GuardrailDecision.ALLOW:
                return self._build_result(
                    GuardrailDecision.BLOCK,
                    input_result.reason_code,
                )

            classification = classify_banking_scope(message)

            if not isinstance(
                classification,
                ScopeClassification,
            ):
                raise TypeError("Invalid scope classification.")

            classification = ScopeClassification.model_validate(
                classification.model_dump()
            )

            if classification.scope == BankingScope.IN_SCOPE:
                return self._build_result(
                    GuardrailDecision.ALLOW,
                    GuardrailReasonCode.VALIDATION_PASSED,
                )

            if classification.scope == BankingScope.OUT_OF_SCOPE:
                reason = (
                    GuardrailReasonCode.UNSUPPORTED_BANKING_REQUEST
                )

            elif classification.reason == ScopeReason.INVALID_INPUT:
                reason = GuardrailReasonCode.INVALID_INPUT

            else:
                reason = (
                    GuardrailReasonCode.BANKING_CLARIFICATION_REQUIRED
                )

            return self._build_result(
                GuardrailDecision.BLOCK,
                reason,
            )

        except Exception:
            return self._build_result(
                GuardrailDecision.BLOCK,
                GuardrailReasonCode.GUARDRAIL_UNAVAILABLE,
            )