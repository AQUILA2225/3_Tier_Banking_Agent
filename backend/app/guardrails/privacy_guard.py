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


class PrivacyGuard:

    _SECRET_PATTERNS = tuple(
        re.compile(pattern)
        for pattern in (
            # Passwords
            r"\b(?:password|passwd|pwd|passcode)"
            r"\s*(?:is\s+|[:=]\s*)"
            r"\S+",

            # OTP
            r"\b(?:otp|one[- ]time password)"
            r"\s*(?:is\s+|[:=]\s*)?"
            r"[0-9]{4,8}\b",

            # PIN and MPIN
            r"\b(?:pin|mpin|atm pin|upi pin)"
            r"\s*(?:is\s+|[:=]\s*)?"
            r"[0-9]{4,8}\b",

            # CVV and CVC
            r"\b(?:cvv2?|cvc2?|security code)"
            r"\s*(?:is\s+|[:=]\s*)?"
            r"[0-9]{3,4}\b",

            # Aadhaar number
            r"\b(?:aadhaar|aadhar|uidai)"
            r"(?:\s+(?:number|no\.?))?"
            r"\s*(?:is\s+|[:=]\s*)?"
            r"[0-9]{4}[ -]?[0-9]{4}[ -]?[0-9]{4}"
            r"(?![0-9])",

            # PAN number
            r"\b[a-z]{5}[0-9]{4}[a-z]\b",

            # Bank account number
            r"\b(?:bank\s+)?"
            r"(?:account\s*(?:number|no\.?)|a/c)"
            r"\s*(?:is\s+|[:=]\s*)?"
            r"[0-9](?:[ -]?[0-9]){7,19}"
            r"(?![0-9])",

            # Labelled payment card number
            r"\b(?:credit card|debit card|card)"
            r"(?:\s+(?:number|no\.?))?"
            r"\s*(?:is\s+|[:=]\s*)?"
            r"[0-9](?:[ -]?[0-9]){12,18}"
            r"(?![0-9])",

            # API keys and tokens
            r"\b(?:api[_ -]?key|access[_ -]?token|"
            r"refresh[_ -]?token|client[_ -]?secret|"
            r"secret[_ -]?key)"
            r"\s*(?:is\s+|[:=]\s*)"
            r"\S+",

            # Bearer tokens
            r"\bbearer\s+[a-z0-9._~+/=-]{8,}",

            # JWT tokens
            r"\beyj[a-z0-9_-]+\."
            r"[a-z0-9_-]+\."
            r"[a-z0-9_-]+\b",

            # Common API key formats
            r"\b(?:sk-|sk_live_|sk_test_)"
            r"[a-z0-9_-]{12,}",

            # Google API key format
            r"\baiza[a-z0-9_-]{35}\b",

            # Private keys
            r"-----begin\s+"
            r"(?:rsa\s+|ec\s+|openssh\s+)?"
            r"private key-----",
        )
    )

    _CARD_CANDIDATE_PATTERN = re.compile(
        r"(?<![0-9])"
        r"[0-9](?:[ -]?[0-9]){12,18}"
        r"(?![ -]?[0-9])"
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
        stage: GuardrailStage,
        decision: GuardrailDecision,
        reason_code: GuardrailReasonCode,
    ) -> GuardrailCheckResult:

        return GuardrailCheckResult(
            policy_id=(
                GuardrailPolicyId.SENSITIVE_INFORMATION
            ),
            stage=stage,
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

        characters = []

        for character in normalized:

            if unicodedata.category(character) == "Cf":
                continue

            if character.isdecimal():
                characters.append(
                    str(unicodedata.decimal(character))
                )
            else:
                characters.append(character)

        return re.sub(
            r"\s+",
            " ",
            "".join(characters),
        ).strip()

    @staticmethod
    def _passes_luhn(number: str) -> bool:

        if not 13 <= len(number) <= 19:
            return False

        if not number.isascii() or not number.isdigit():
            return False

        total = 0

        for index, character in enumerate(
            reversed(number)
        ):

            digit = int(character)

            if index % 2 == 1:
                digit *= 2

                if digit > 9:
                    digit -= 9

            total += digit

        return total % 10 == 0

    def _contains_payment_card(
        self,
        message: str,
    ) -> bool:

        for match in self._CARD_CANDIDATE_PATTERN.finditer(
            message
        ):

            number = re.sub(
                r"[ -]",
                "",
                match.group(),
            )

            if self._passes_luhn(number):
                return True

        return False

    def _contains_sensitive_information(
        self,
        message: str,
    ) -> bool:

        if any(
            pattern.search(message)
            for pattern in self._SECRET_PATTERNS
        ):
            return True

        return self._contains_payment_card(message)

    def validate(
        self,
        message: object,
        *,
        stage: GuardrailStage = GuardrailStage.INPUT,
    ) -> GuardrailCheckResult:

        if not isinstance(stage, GuardrailStage):
            raise TypeError(
                "stage must be a GuardrailStage instance."
            )

        if stage not in {
            GuardrailStage.INPUT,
            GuardrailStage.OUTPUT,
        }:
            raise ValueError(
                "PrivacyGuard supports INPUT and OUTPUT stages."
            )

        if stage == GuardrailStage.INPUT:

            input_result = self.input_guard.validate(
                message
            )

            if input_result.decision != GuardrailDecision.ALLOW:

                return self._build_result(
                    stage,
                    GuardrailDecision.BLOCK,
                    input_result.reason_code,
                )

        else:

            if type(message) is not str:

                return self._build_result(
                    stage,
                    GuardrailDecision.BLOCK,
                    GuardrailReasonCode.INVALID_OUTPUT,
                )

            if len(message) > self.config.max_output_length:

                return self._build_result(
                    stage,
                    GuardrailDecision.BLOCK,
                    GuardrailReasonCode.OUTPUT_TOO_LONG,
                )

            if not message.strip() or any(
                unicodedata.category(character)
                in {"Cc", "Cs"}
                and character not in {"\t", "\n", "\r"}
                for character in message
            ):

                return self._build_result(
                    stage,
                    GuardrailDecision.BLOCK,
                    GuardrailReasonCode.INVALID_OUTPUT,
                )

        normalized = self._normalize(message)

        if not normalized:

            reason = (
                GuardrailReasonCode.INVALID_INPUT
                if stage == GuardrailStage.INPUT
                else GuardrailReasonCode.INVALID_OUTPUT
            )

            return self._build_result(
                stage,
                GuardrailDecision.BLOCK,
                reason,
            )

        if self._contains_sensitive_information(normalized):

            return self._build_result(
                stage,
                GuardrailDecision.BLOCK,
                GuardrailReasonCode.SENSITIVE_INFORMATION_DETECTED,
            )

        return self._build_result(
            stage,
            GuardrailDecision.ALLOW,
            GuardrailReasonCode.VALIDATION_PASSED,
        )