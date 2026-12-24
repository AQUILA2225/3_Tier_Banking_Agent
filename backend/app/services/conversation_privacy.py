import unicodedata
from dataclasses import dataclass, field

from app.guardrails.config import (
    DEFAULT_GUARDRAIL_CONFIG,
    GuardrailConfig,
)
from app.guardrails.privacy_guard import PrivacyGuard
from app.guardrails.prompt_guard import PromptGuard
from app.schemas.guardrail import (
    GuardrailCheckResult,
    GuardrailDecision,
    GuardrailPolicyId,
    GuardrailReasonCode,
    GuardrailStage,
)


@dataclass(frozen=True, slots=True)
class SanitizedConversationTurn:
    user_message: str = field(repr=False)
    assistant_message: str = field(repr=False)


class ConversationPrivacyService:

    MAX_USER_LENGTH = 2000
    MAX_ASSISTANT_LENGTH = 4000

    def __init__(
        self,
        config: GuardrailConfig = DEFAULT_GUARDRAIL_CONFIG,
    ) -> None:

        if not isinstance(config, GuardrailConfig):
            raise TypeError(
                "config must be a GuardrailConfig instance."
            )

        self.config = config
        self.privacy_guard = PrivacyGuard(config=config)
        self.prompt_guard = PromptGuard(config=config)

    @staticmethod
    def _sanitize(
        message: object,
        max_length: int,
    ) -> str | None:

        if type(message) is not str:
            return None

        if not message or len(message) > max_length:
            return None

        for character in message:

            category = unicodedata.category(character)

            if category in {"Cf", "Cs"}:
                return None

            if (
                category == "Cc"
                and character not in {"\t", "\n", "\r"}
            ):
                return None

        sanitized = " ".join(message.split())

        if not sanitized:
            return None

        normalized = unicodedata.normalize(
            "NFKC",
            sanitized,
        )

        # Conservative memory-only policy:
        # exclude numeric financial values and identifiers.
        if any(
            character.isnumeric()
            for representation in (sanitized, normalized)
            for character in representation
        ):
            return None

        # Exclude common currency symbols.
        if any(
            unicodedata.category(character) == "Sc"
            for representation in (sanitized, normalized)
            for character in representation
        ):
            return None

        return sanitized

    def _is_allowed(
        self,
        result: object,
        *,
        policy_id: GuardrailPolicyId,
        stage: GuardrailStage,
    ) -> bool:

        return (
            isinstance(result, GuardrailCheckResult)
            and result.policy_id is policy_id
            and result.stage is stage
            and result.decision is GuardrailDecision.ALLOW
            and result.reason_code
            is GuardrailReasonCode.VALIDATION_PASSED
            and result.policy_version
            == self.config.policy_version
        )

    def prepare_turn(
        self,
        *,
        user_message: object,
        assistant_message: object,
        input_approved: bool,
        output_approved: bool,
    ) -> SanitizedConversationTurn | None:

        # These flags must originate from trusted backend
        # guardrail evaluations, never from client input.
        if input_approved is not True:
            return None

        if output_approved is not True:
            return None

        try:
            safe_user = self._sanitize(
                user_message,
                min(
                    self.MAX_USER_LENGTH,
                    self.config.max_input_length,
                ),
            )

            safe_assistant = self._sanitize(
                assistant_message,
                min(
                    self.MAX_ASSISTANT_LENGTH,
                    self.config.max_output_length,
                ),
            )

            if safe_user is None or safe_assistant is None:
                return None

            # Check original input before storing
            # its sanitized representation.
            if not self._is_allowed(
                self.prompt_guard.validate(user_message),
                policy_id=GuardrailPolicyId.PROMPT_INJECTION,
                stage=GuardrailStage.INPUT,
            ):
                return None

            # Check original and sanitized representations.
            for message in (user_message, safe_user):

                if not self._is_allowed(
                    self.privacy_guard.validate(
                        message,
                        stage=GuardrailStage.INPUT,
                    ),
                    policy_id=GuardrailPolicyId.SENSITIVE_INFORMATION,
                    stage=GuardrailStage.INPUT,
                ):
                    return None

            for message in (
                assistant_message,
                safe_assistant,
            ):

                if not self._is_allowed(
                    self.privacy_guard.validate(
                        message,
                        stage=GuardrailStage.OUTPUT,
                    ),
                    policy_id=GuardrailPolicyId.SENSITIVE_INFORMATION,
                    stage=GuardrailStage.OUTPUT,
                ):
                    return None

            # PromptGuard currently supports INPUT only.
            # Reuse it conservatively for stored assistant
            # text that could become future prompt context.
            for message in (
                safe_user,
                safe_assistant,
            ):

                if not self._is_allowed(
                    self.prompt_guard.validate(message),
                    policy_id=GuardrailPolicyId.PROMPT_INJECTION,
                    stage=GuardrailStage.INPUT,
                ):
                    return None

            return SanitizedConversationTurn(
                user_message=safe_user,
                assistant_message=safe_assistant,
            )

        except Exception:
            # Fail closed without exposing customer data.
            return None