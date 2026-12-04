import json
from types import MappingProxyType

from pydantic import ValidationError

from app.guardrails.config import (
    DEFAULT_GUARDRAIL_CONFIG,
    GuardrailConfig,
)
from app.schemas.agent_tool import (
    AgentToolName,
    GetAccountsArguments,
    GetAccountBalanceArguments,
    GetBeneficiariesArguments,
    GetTransactionHistoryArguments,
    GetTransactionStatusArguments,
    InitiateTransferArguments,
    ToolArguments,
)
from app.schemas.guardrail import (
    GuardrailCheckResult,
    GuardrailDecision,
    GuardrailPolicyId,
    GuardrailReasonCode,
    GuardrailStage,
)


TOOL_ARGUMENT_SCHEMAS = MappingProxyType(
    {
        AgentToolName.GET_ACCOUNTS:
            GetAccountsArguments,

        AgentToolName.GET_ACCOUNT_BALANCE:
            GetAccountBalanceArguments,

        AgentToolName.GET_BENEFICIARIES:
            GetBeneficiariesArguments,

        AgentToolName.GET_TRANSACTION_HISTORY:
            GetTransactionHistoryArguments,

        AgentToolName.GET_TRANSACTION_STATUS:
            GetTransactionStatusArguments,

        AgentToolName.INITIATE_TRANSFER:
            InitiateTransferArguments,
    }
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


class ToolGuard:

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
        policy_id: GuardrailPolicyId,
        decision: GuardrailDecision,
        reason_code: GuardrailReasonCode,
    ) -> GuardrailCheckResult:

        return GuardrailCheckResult(
            policy_id=policy_id,
            stage=GuardrailStage.TOOL,
            decision=decision,
            reason_code=reason_code,
            policy_version=self.config.policy_version,
        )

    def validate_tool_name(
        self,
        tool_name: object,
    ) -> GuardrailCheckResult:

        if type(tool_name) is not str:

            return self._build_result(
                GuardrailPolicyId.TOOL_ALLOWLIST,
                GuardrailDecision.BLOCK,
                GuardrailReasonCode.TOOL_NOT_ALLOWED,
            )

        try:
            name = AgentToolName(tool_name)
        except ValueError:

            return self._build_result(
                GuardrailPolicyId.TOOL_ALLOWLIST,
                GuardrailDecision.BLOCK,
                GuardrailReasonCode.TOOL_NOT_ALLOWED,
            )

        if name not in TOOL_ARGUMENT_SCHEMAS:

            return self._build_result(
                GuardrailPolicyId.TOOL_ALLOWLIST,
                GuardrailDecision.BLOCK,
                GuardrailReasonCode.TOOL_NOT_ALLOWED,
            )

        return self._build_result(
            GuardrailPolicyId.TOOL_ALLOWLIST,
            GuardrailDecision.ALLOW,
            GuardrailReasonCode.VALIDATION_PASSED,
        )

    def validate_call_limit(
        self,
        completed_calls: object,
    ) -> GuardrailCheckResult:

        if (
            type(completed_calls) is not int
            or completed_calls < 0
            or completed_calls >= self.config.max_tool_calls
        ):

            return self._build_result(
                GuardrailPolicyId.FAIL_CLOSED,
                GuardrailDecision.BLOCK,
                GuardrailReasonCode.TOOL_CALL_LIMIT_EXCEEDED,
            )

        return self._build_result(
            GuardrailPolicyId.FAIL_CLOSED,
            GuardrailDecision.ALLOW,
            GuardrailReasonCode.VALIDATION_PASSED,
        )

    def validate_arguments(
        self,
        tool_name: object,
        arguments_json: object,
    ) -> tuple[
        GuardrailCheckResult,
        ToolArguments | None,
    ]:

        name_result = self.validate_tool_name(tool_name)

        if name_result.decision != GuardrailDecision.ALLOW:

            return name_result, None

        if type(arguments_json) is not str:

            return self._build_result(
                GuardrailPolicyId.TOOL_ARGUMENT_VALIDATION,
                GuardrailDecision.BLOCK,
                GuardrailReasonCode.INVALID_TOOL_ARGUMENTS,
            ), None

        try:

            encoded = arguments_json.encode("utf-8")

        except UnicodeError:

            return self._build_result(
                GuardrailPolicyId.TOOL_ARGUMENT_VALIDATION,
                GuardrailDecision.BLOCK,
                GuardrailReasonCode.INVALID_TOOL_ARGUMENTS,
            ), None

        if len(encoded) > self.config.max_tool_argument_bytes:

            return self._build_result(
                GuardrailPolicyId.TOOL_ARGUMENT_VALIDATION,
                GuardrailDecision.BLOCK,
                GuardrailReasonCode.TOOL_ARGUMENTS_TOO_LARGE,
            ), None

        try:

            arguments = json.loads(
                arguments_json,
                object_pairs_hook=_reject_duplicate_keys,
                parse_constant=_reject_invalid_constant,
            )

            if type(arguments) is not dict:
                raise ValueError(
                    "Arguments must be a JSON object."
                )

            schema = TOOL_ARGUMENT_SCHEMAS[
                AgentToolName(tool_name)
            ]

            validated = schema.model_validate(arguments)

        except (
            ValueError,
            TypeError,
            ValidationError,
            RecursionError,
        ):

            return self._build_result(
                GuardrailPolicyId.TOOL_ARGUMENT_VALIDATION,
                GuardrailDecision.BLOCK,
                GuardrailReasonCode.INVALID_TOOL_ARGUMENTS,
            ), None

        return self._build_result(
            GuardrailPolicyId.TOOL_ARGUMENT_VALIDATION,
            GuardrailDecision.ALLOW,
            GuardrailReasonCode.VALIDATION_PASSED,
        ), validated