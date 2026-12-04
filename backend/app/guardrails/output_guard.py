import json
from collections.abc import Callable

from guardrails import Guard
from pydantic import ValidationError

from app.guardrails.config import (
    DEFAULT_GUARDRAIL_CONFIG,
    GuardrailConfig,
)
from app.guardrails.privacy_guard import PrivacyGuard
from app.schemas.agent_output import (
    AgentOutput,
    AgentResponseType,
)
from app.schemas.guardrail import (
    GuardrailCheckResult,
    GuardrailDecision,
    GuardrailPolicyId,
    GuardrailReasonCode,
    GuardrailStage,
)


def _create_guard():
    return Guard.for_pydantic(
        output_class=AgentOutput,
    )


def _reject_duplicate_keys(pairs):

    result = {}

    for key, value in pairs:

        if key in result:
            raise ValueError("Duplicate JSON key.")

        result[key] = value

    return result


def _reject_invalid_constant(value):

    raise ValueError("Invalid JSON constant.")


class OutputGuard:

    _BACKEND_DEPENDENT_TYPES = frozenset(
        {
            AgentResponseType.ACCOUNT_INFORMATION,
            AgentResponseType.TRANSACTION_INFORMATION,
            AgentResponseType.CONFIRMATION_REQUIRED,
            AgentResponseType.HUMAN_REVIEW_REQUIRED,
        }
    )

    def __init__(
        self,
        config: GuardrailConfig = DEFAULT_GUARDRAIL_CONFIG,
        *,
        guard_factory: Callable = _create_guard,
    ) -> None:

        if not isinstance(config, GuardrailConfig):
            raise TypeError(
                "config must be a GuardrailConfig instance."
            )

        if not callable(guard_factory):
            raise TypeError(
                "guard_factory must be callable."
            )

        self.config = config
        self.privacy_guard = PrivacyGuard(config=config)
        self._guard_factory = guard_factory

    def _build_result(
        self,
        decision: GuardrailDecision,
        reason_code: GuardrailReasonCode,
    ) -> GuardrailCheckResult:

        return GuardrailCheckResult(
            policy_id=GuardrailPolicyId.OUTPUT_VALIDATION,
            stage=GuardrailStage.OUTPUT,
            decision=decision,
            reason_code=reason_code,
            policy_version=self.config.policy_version,
        )

    def validate(
        self,
        output: object,
        *,
        trusted_response_types: frozenset[
            AgentResponseType
        ] = frozenset(),
    ) -> GuardrailCheckResult:

        if (
            type(trusted_response_types) is not frozenset
            or any(
                not isinstance(item, AgentResponseType)
                for item in trusted_response_types
            )
        ):
            return self._build_result(
                GuardrailDecision.BLOCK,
                GuardrailReasonCode.INVALID_OUTPUT,
            )

        # 1. Basic output and privacy validation

        privacy_result = self.privacy_guard.validate(
            output,
            stage=GuardrailStage.OUTPUT,
        )

        if privacy_result.decision != GuardrailDecision.ALLOW:

            return self._build_result(
                GuardrailDecision.BLOCK,
                privacy_result.reason_code,
            )

        # 2. Strict JSON and Pydantic validation

        try:

            parsed = json.loads(
                output,
                object_pairs_hook=_reject_duplicate_keys,
                parse_constant=_reject_invalid_constant,
            )

            if type(parsed) is not dict:
                raise ValueError(
                    "Output must be a JSON object."
                )

            validated = AgentOutput.model_validate(
                parsed
            )

        except (
            ValueError,
            TypeError,
            ValidationError,
            RecursionError,
        ):

            return self._build_result(
                GuardrailDecision.BLOCK,
                GuardrailReasonCode.INVALID_OUTPUT,
            )

        # 3. Require trusted backend evidence

        if (
            validated.response_type
            in self._BACKEND_DEPENDENT_TYPES
            and validated.response_type
            not in trusted_response_types
        ):

            return self._build_result(
                GuardrailDecision.BLOCK,
                GuardrailReasonCode.UNSUPPORTED_FINANCIAL_CLAIM,
            )

        # 4. Guardrails AI structured validation

        try:

            guard = self._guard_factory()

            canonical_output = validated.model_dump_json()

            outcome = guard.parse(
                canonical_output,
                num_reasks=self.config.max_reasks,
            )

            if outcome.validation_passed is not True:

                return self._build_result(
                    GuardrailDecision.BLOCK,
                    GuardrailReasonCode.INVALID_OUTPUT,
                )

            guardrails_output = AgentOutput.model_validate(
                outcome.validated_output
            )

            # Guardrails must not silently change
            # the response type or message code.

            if guardrails_output != validated:

                return self._build_result(
                    GuardrailDecision.BLOCK,
                    GuardrailReasonCode.INVALID_OUTPUT,
                )

        except Exception:

            # Do not expose exception messages or
            # raw model output to customers.

            return self._build_result(
                GuardrailDecision.BLOCK,
                GuardrailReasonCode.GUARDRAIL_UNAVAILABLE,
            )

        return self._build_result(
            GuardrailDecision.ALLOW,
            GuardrailReasonCode.VALIDATION_PASSED,
        )