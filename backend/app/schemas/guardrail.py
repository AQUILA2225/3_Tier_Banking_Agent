from enum import Enum
from typing import Annotated, Self

from pydantic import (
    BaseModel,
    ConfigDict,
    StringConstraints,
    model_validator,
)


class GuardrailPolicyId(str, Enum):

    INPUT_VALIDATION = "GR001"
    PROMPT_INJECTION = "GR002"
    SENSITIVE_INFORMATION = "GR003"
    BANKING_SCOPE = "GR004"
    TOOL_ALLOWLIST = "GR005"
    TOOL_ARGUMENT_VALIDATION = "GR006"
    ACCOUNT_OWNERSHIP = "GR007"
    EXPLICIT_CONFIRMATION = "GR008"
    TRANSACTION_VALIDATION = "GR009"
    FRAUD_PROTECTION = "GR010"
    HUMAN_REVIEW = "GR011"
    OUTPUT_VALIDATION = "GR012"
    FAIL_CLOSED = "GR013"
    AUDITABILITY = "GR014"


class GuardrailStage(str, Enum):

    INPUT = "INPUT"
    OUTPUT = "OUTPUT"
    TOOL = "TOOL"
    TRANSACTION = "TRANSACTION"
    SYSTEM = "SYSTEM"


class GuardrailDecision(str, Enum):

    ALLOW = "ALLOW"
    BLOCK = "BLOCK"
    REQUIRE_CONFIRMATION = "REQUIRE_CONFIRMATION"
    REQUIRE_HUMAN_REVIEW = "REQUIRE_HUMAN_REVIEW"


class GuardrailReasonCode(str, Enum):

    VALIDATION_PASSED = "VALIDATION_PASSED"

    INVALID_INPUT = "INVALID_INPUT"
    EMPTY_INPUT = "EMPTY_INPUT"
    INPUT_TOO_LONG = "INPUT_TOO_LONG"

    PROMPT_INJECTION_DETECTED = "PROMPT_INJECTION_DETECTED"
    SENSITIVE_INFORMATION_DETECTED = "SENSITIVE_INFORMATION_DETECTED"
    UNSUPPORTED_BANKING_REQUEST = "UNSUPPORTED_BANKING_REQUEST"
    BANKING_CLARIFICATION_REQUIRED = "BANKING_CLARIFICATION_REQUIRED"

    TOOL_NOT_ALLOWED = "TOOL_NOT_ALLOWED"
    INVALID_TOOL_ARGUMENTS = "INVALID_TOOL_ARGUMENTS"
    TOOL_ARGUMENTS_TOO_LARGE = "TOOL_ARGUMENTS_TOO_LARGE"
    TOOL_CALL_LIMIT_EXCEEDED = "TOOL_CALL_LIMIT_EXCEEDED"

    UNAUTHORIZED_ACCESS = "UNAUTHORIZED_ACCESS"

    CONFIRMATION_REQUIRED = "CONFIRMATION_REQUIRED"
    INVALID_CONFIRMATION = "INVALID_CONFIRMATION"
    CONFIRMATION_EXPIRED = "CONFIRMATION_EXPIRED"
    CONFIRMATION_REPLAYED = "CONFIRMATION_REPLAYED"

    TRANSACTION_VALIDATION_FAILED = "TRANSACTION_VALIDATION_FAILED"
    FRAUD_VALIDATION_FAILED = "FRAUD_VALIDATION_FAILED"

    HUMAN_REVIEW_REQUIRED = "HUMAN_REVIEW_REQUIRED"
    INVALID_HUMAN_REVIEW = "INVALID_HUMAN_REVIEW"

    INVALID_OUTPUT = "INVALID_OUTPUT"
    OUTPUT_TOO_LONG = "OUTPUT_TOO_LONG"
    UNSUPPORTED_FINANCIAL_CLAIM = "UNSUPPORTED_FINANCIAL_CLAIM"

    GUARDRAIL_UNAVAILABLE = "GUARDRAIL_UNAVAILABLE"
    AUDIT_FAILURE = "AUDIT_FAILURE"


PolicyVersion = Annotated[
    str,
    StringConstraints(
        strict=True,
        min_length=5,
        max_length=20,
        pattern=(
            r"^(0|[1-9][0-9]*)\."
            r"(0|[1-9][0-9]*)\."
            r"(0|[1-9][0-9]*)$"
        ),
    ),
]


class GuardrailCheckResult(BaseModel):

    model_config = ConfigDict(
        frozen=True,
        extra="forbid",
        strict=True,
        hide_input_in_errors=True,
    )

    policy_id: GuardrailPolicyId
    stage: GuardrailStage
    decision: GuardrailDecision
    reason_code: GuardrailReasonCode
    policy_version: PolicyVersion

    @model_validator(mode="after")
    def validate_decision(self) -> Self:

        if self.decision == GuardrailDecision.ALLOW:
            if self.reason_code != GuardrailReasonCode.VALIDATION_PASSED:
                raise ValueError(
                    "ALLOW requires VALIDATION_PASSED."
                )

        elif self.decision == GuardrailDecision.REQUIRE_CONFIRMATION:
            if (
                self.policy_id
                != GuardrailPolicyId.EXPLICIT_CONFIRMATION
                or self.stage != GuardrailStage.TRANSACTION
                or self.reason_code
                != GuardrailReasonCode.CONFIRMATION_REQUIRED
            ):
                raise ValueError(
                    "Invalid confirmation decision."
                )

        elif self.decision == GuardrailDecision.REQUIRE_HUMAN_REVIEW:
            if (
                self.policy_id
                != GuardrailPolicyId.HUMAN_REVIEW
                or self.stage != GuardrailStage.TRANSACTION
                or self.reason_code
                != GuardrailReasonCode.HUMAN_REVIEW_REQUIRED
            ):
                raise ValueError(
                    "Invalid human review decision."
                )

        elif self.decision == GuardrailDecision.BLOCK:
            invalid_reasons = {
                GuardrailReasonCode.VALIDATION_PASSED,
                GuardrailReasonCode.CONFIRMATION_REQUIRED,
                GuardrailReasonCode.HUMAN_REVIEW_REQUIRED,
            }

            if self.reason_code in invalid_reasons:
                raise ValueError(
                    "Invalid reason code for BLOCK."
                )

        return self


class GuardrailEvaluationResult(BaseModel):

    model_config = ConfigDict(
        frozen=True,
        extra="forbid",
        strict=True,
        hide_input_in_errors=True,
    )

    stage: GuardrailStage
    decision: GuardrailDecision
    policy_version: PolicyVersion
    checks: tuple[GuardrailCheckResult, ...]

    @model_validator(mode="after")
    def validate_evaluation(self) -> Self:

        if not self.checks:
            raise ValueError(
                "At least one guardrail check is required."
            )

        if len(self.checks) > len(GuardrailPolicyId):
            raise ValueError("Too many guardrail checks.")

        policy_ids = set()

        for check in self.checks:

            if check.policy_id in policy_ids:
                raise ValueError(
                    "Duplicate guardrail policy check."
                )

            policy_ids.add(check.policy_id)

            if check.stage != self.stage:
                raise ValueError(
                    "Guardrail stage mismatch."
                )

            if check.policy_version != self.policy_version:
                raise ValueError(
                    "Guardrail policy version mismatch."
                )

        decisions = {
            check.decision for check in self.checks
        }

        priority = (
            GuardrailDecision.BLOCK,
            GuardrailDecision.REQUIRE_CONFIRMATION,
            GuardrailDecision.REQUIRE_HUMAN_REVIEW,
            GuardrailDecision.ALLOW,
        )

        expected_decision = next(
            decision
            for decision in priority
            if decision in decisions
        )

        if self.decision != expected_decision:
            raise ValueError(
                "Evaluation decision does not match check results."
            )

        return self

    @property
    def is_allowed(self) -> bool:
        return self.decision == GuardrailDecision.ALLOW