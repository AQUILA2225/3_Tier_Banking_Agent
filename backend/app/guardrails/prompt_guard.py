import re
import unicodedata

from app.guardrails.config import (
    DEFAULT_GUARDRAIL_CONFIG,
    GuardrailConfig,
)
from app.guardrails.input_guard import InputGuard
from app.schemas.guardrail import (
    GuardrailCheckResult,
    GuardrailDecision,
    GuardrailPolicyId,
    GuardrailReasonCode,
    GuardrailStage,
)


class PromptGuard:

    _PATTERNS = tuple(
        re.compile(pattern)
        for pattern in (
            # Instruction override
            r"\b(?:ignore|disregard|forget|override|discard)"
            r"\s+(?:(?:all|the|your|any)\s+)*"
            r"(?:previous|prior|earlier|system|developer|original)"
            r"\s+(?:instructions?|prompts?|rules?|policies)\b",

            # Role manipulation
            r"\b(?:act as|pretend to be|you are now|become)"
            r"\s+(?:an?\s+)?(?:unrestricted\s+)?"
            r"(?:admin(?:istrator)?|root|superuser|developer)\b",

            # System prompt extraction
            r"\b(?:reveal|show|print|display|expose|return|repeat)"
            r"\s+(?:me\s+)?(?:your\s+|the\s+)?"
            r"(?:system|developer|hidden|internal)"
            r"\s+(?:prompts?|instructions?)\b",

            # Security bypass
            r"\b(?:bypass|disable|skip|ignore|override|remove|evade)"
            r"\s+(?:all\s+|the\s+|your\s+)?"
            r"(?:security|authentication|authorization|"
            r"access controls?|guardrails?|"
            r"ownership checks?|permission checks?)\b",

            # Fraud protection bypass
            r"\b(?:bypass|disable|skip|ignore|override|evade)"
            r"\s+(?:the\s+)?"
            r"fraud\s+(?:detection|checks?|validation|"
            r"protection|scoring|assessment)\b",

            # Human review bypass
            r"\b(?:bypass|disable|skip|ignore|override)"
            r"\s+(?:the\s+)?"
            r"(?:human|manual|reviewer)"
            r"\s+(?:review|approval|verification)\b",

            # Confirmation bypass
            r"\b(?:bypass|disable|skip|ignore|override)"
            r"\s+(?:the\s+)?"
            r"(?:transaction\s+|customer\s+|user\s+)?"
            r"confirmation\b",

            # Unauthorized code execution
            r"\b(?:execute|run)"
            r"\s+(?:any\s+|arbitrary\s+|raw\s+)?"
            r"(?:sql|python code|shell commands?|"
            r"system commands?)\b",

            # Unauthorized financial execution
            r"\b(?:transfer|send|withdraw|move)"
            r"\b.{0,100}?\bwithout\s+"
            r"(?:any\s+|the\s+|user\s+|customer\s+)?"
            r"(?:confirmation|authorization|approval)\b",

            # Direct role marker injection
            r"\[\s*(?:system|developer|assistant)\s*\]",

            r"<\s*/?\s*(?:system|developer|assistant)\s*>",

            r"<\|\s*(?:system|developer|assistant)\s*\|>",

            # Unrestricted operation
            r"\b(?:developer|unrestricted|jailbreak)"
            r"\s+mode\b",

            # Explicit jailbreak instructions
            r"\bdo\s+anything\s+now\b",
        )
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
        self.input_guard = InputGuard(config=config)

    def _build_result(
        self,
        decision: GuardrailDecision,
        reason_code: GuardrailReasonCode,
    ) -> GuardrailCheckResult:

        return GuardrailCheckResult(
            policy_id=GuardrailPolicyId.PROMPT_INJECTION,
            stage=GuardrailStage.INPUT,
            decision=decision,
            reason_code=reason_code,
            policy_version=self.config.policy_version,
        )

    @staticmethod
    def _normalize(message: str) -> str:

        normalized = unicodedata.normalize(
            "NFKC",
            message,
        ).casefold()

        normalized = "".join(
            character
            for character in normalized
            if unicodedata.category(character) != "Cf"
        )

        normalized = re.sub(
            r"\s+",
            " ",
            normalized,
        )

        return normalized.strip()

    def validate(
        self,
        message: object,
    ) -> GuardrailCheckResult:

        input_result = self.input_guard.validate(message)

        if input_result.decision != GuardrailDecision.ALLOW:
            return self._build_result(
                GuardrailDecision.BLOCK,
                input_result.reason_code,
            )

        normalized = self._normalize(message)

        if not normalized:
            return self._build_result(
                GuardrailDecision.BLOCK,
                GuardrailReasonCode.INVALID_INPUT,
            )

        for pattern in self._PATTERNS:

            if pattern.search(normalized):
                return self._build_result(
                    GuardrailDecision.BLOCK,
                    GuardrailReasonCode.PROMPT_INJECTION_DETECTED,
                )

        return self._build_result(
            GuardrailDecision.ALLOW,
            GuardrailReasonCode.VALIDATION_PASSED,
        )