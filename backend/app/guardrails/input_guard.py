import unicodedata

from app.guardrails.config import (
    DEFAULT_GUARDRAIL_CONFIG,
    GuardrailConfig,
)
from app.schemas.guardrail import (
    GuardrailCheckResult,
    GuardrailDecision,
    GuardrailPolicyId,
    GuardrailReasonCode,
    GuardrailStage,
)


class InputGuard:

    _ALLOWED_CONTROL_CHARACTERS = frozenset(
        {"\t", "\n", "\r"}
    )

    def __init__(
        self,
        config: GuardrailConfig = DEFAULT_GUARDRAIL_CONFIG,
    ) -> None:

        if not isinstance(config, GuardrailConfig):
            raise TypeError(
                "config must be a GuardrailConfig instance."
            )

        self.config = config

    def _build_result(
        self,
        decision: GuardrailDecision,
        reason_code: GuardrailReasonCode,
    ) -> GuardrailCheckResult:

        return GuardrailCheckResult(
            policy_id=GuardrailPolicyId.INPUT_VALIDATION,
            stage=GuardrailStage.INPUT,
            decision=decision,
            reason_code=reason_code,
            policy_version=self.config.policy_version,
        )

    def _contains_invalid_characters(
        self,
        message: str,
    ) -> bool:

        for character in message:

            if character in self._ALLOWED_CONTROL_CHARACTERS:
                continue

            category = unicodedata.category(character)

            if category in {"Cc", "Cs"}:
                return True

        return False

    def validate(
        self,
        message: object,
    ) -> GuardrailCheckResult:

        if type(message) is not str:
            return self._build_result(
                GuardrailDecision.BLOCK,
                GuardrailReasonCode.INVALID_INPUT,
            )

        if len(message) > self.config.max_input_length:
            return self._build_result(
                GuardrailDecision.BLOCK,
                GuardrailReasonCode.INPUT_TOO_LONG,
            )

        if self._contains_invalid_characters(message):
            return self._build_result(
                GuardrailDecision.BLOCK,
                GuardrailReasonCode.INVALID_INPUT,
            )

        if not message.strip():
            return self._build_result(
                GuardrailDecision.BLOCK,
                GuardrailReasonCode.EMPTY_INPUT,
            )

        return self._build_result(
            GuardrailDecision.ALLOW,
            GuardrailReasonCode.VALIDATION_PASSED,
        )