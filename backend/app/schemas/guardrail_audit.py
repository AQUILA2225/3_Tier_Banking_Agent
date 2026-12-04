from enum import Enum
from typing import Self
from uuid import UUID, uuid4

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)

from app.schemas.guardrail import (
    GuardrailDecision,
    GuardrailEvaluationResult,
    GuardrailPolicyId,
    GuardrailReasonCode,
    GuardrailStage,
)


class GuardrailAuditEvent(str, Enum):

    EVALUATION_ALLOWED = "GUARDRAIL_EVALUATION_ALLOWED"

    INPUT_BLOCKED = "GUARDRAIL_INPUT_BLOCKED"

    PROMPT_INJECTION_BLOCKED = (
        "GUARDRAIL_PROMPT_INJECTION_BLOCKED"
    )

    PRIVACY_BLOCKED = "GUARDRAIL_PRIVACY_BLOCKED"

    SCOPE_BLOCKED = "GUARDRAIL_SCOPE_BLOCKED"

    OUTPUT_BLOCKED = "GUARDRAIL_OUTPUT_BLOCKED"

    TOOL_BLOCKED = "GUARDRAIL_TOOL_BLOCKED"

    CONFIRMATION_REQUIRED = (
        "GUARDRAIL_CONFIRMATION_REQUIRED"
    )

    TRANSACTION_BLOCKED = (
        "GUARDRAIL_TRANSACTION_BLOCKED"
    )

    HUMAN_REVIEW_REQUIRED = (
        "GUARDRAIL_HUMAN_REVIEW_REQUIRED"
    )

    EVALUATION_FAILED = "GUARDRAIL_EVALUATION_FAILED"


def resolve_audit_event(
    evaluation: GuardrailEvaluationResult,
) -> GuardrailAuditEvent:

    if evaluation.decision == GuardrailDecision.ALLOW:

        return GuardrailAuditEvent.EVALUATION_ALLOWED

    if (
        evaluation.decision
        == GuardrailDecision.REQUIRE_CONFIRMATION
    ):

        return GuardrailAuditEvent.CONFIRMATION_REQUIRED

    if (
        evaluation.decision
        == GuardrailDecision.REQUIRE_HUMAN_REVIEW
    ):

        return GuardrailAuditEvent.HUMAN_REVIEW_REQUIRED

    blocked_checks = tuple(
        check
        for check in evaluation.checks
        if check.decision == GuardrailDecision.BLOCK
    )

    if any(
        check.reason_code in {
            GuardrailReasonCode.GUARDRAIL_UNAVAILABLE,
            GuardrailReasonCode.AUDIT_FAILURE,
        }
        for check in blocked_checks
    ):

        return GuardrailAuditEvent.EVALUATION_FAILED

    blocked_policies = {
        check.policy_id
        for check in blocked_checks
    }

    policy_events = (
        (
            GuardrailPolicyId.PROMPT_INJECTION,
            GuardrailAuditEvent.PROMPT_INJECTION_BLOCKED,
        ),
        (
            GuardrailPolicyId.SENSITIVE_INFORMATION,
            GuardrailAuditEvent.PRIVACY_BLOCKED,
        ),
        (
            GuardrailPolicyId.BANKING_SCOPE,
            GuardrailAuditEvent.SCOPE_BLOCKED,
        ),
    )

    for policy_id, event in policy_events:

        if policy_id in blocked_policies:

            return event

    stage_events = {
        GuardrailStage.INPUT:
            GuardrailAuditEvent.INPUT_BLOCKED,

        GuardrailStage.OUTPUT:
            GuardrailAuditEvent.OUTPUT_BLOCKED,

        GuardrailStage.TOOL:
            GuardrailAuditEvent.TOOL_BLOCKED,

        GuardrailStage.TRANSACTION:
            GuardrailAuditEvent.TRANSACTION_BLOCKED,

        GuardrailStage.SYSTEM:
            GuardrailAuditEvent.EVALUATION_FAILED,
    }

    return stage_events[evaluation.stage]


class GuardrailAuditRecord(BaseModel):

    model_config = ConfigDict(
        frozen=True,
        strict=True,
        extra="forbid",
        hide_input_in_errors=True,
        revalidate_instances="always",
    )

    event_id: UUID = Field(default_factory=uuid4)

    event: GuardrailAuditEvent

    evaluation: GuardrailEvaluationResult

    user_id: UUID | None = None

    transaction_id: UUID | None = None

    request_id: UUID | None = None

    @field_validator(
        "event_id",
        "user_id",
        "transaction_id",
        "request_id",
    )
    @classmethod
    def validate_uuid(
        cls,
        value: UUID | None,
    ) -> UUID | None:

        if value is not None and value.int == 0:

            raise ValueError(
                "Nil UUID is not permitted."
            )

        return value

    @model_validator(mode="after")
    def validate_record(self) -> Self:

        expected_event = resolve_audit_event(
            self.evaluation
        )

        if self.event != expected_event:

            raise ValueError(
                "Audit event does not match evaluation."
            )

        if self.transaction_id is not None:

            if self.user_id is None:

                raise ValueError(
                    "Transaction audit requires "
                    "a trusted user ID."
                )

            if (
                self.evaluation.stage
                != GuardrailStage.TRANSACTION
            ):

                raise ValueError(
                    "Transaction ID requires "
                    "TRANSACTION stage."
                )

        return self

    @classmethod
    def from_evaluation(
        cls,
        evaluation: GuardrailEvaluationResult,
        *,
        user_id: UUID | None = None,
        transaction_id: UUID | None = None,
        request_id: UUID | None = None,
    ) -> Self:

        return cls(
            event=resolve_audit_event(evaluation),
            evaluation=evaluation,
            user_id=user_id,
            transaction_id=transaction_id,
            request_id=request_id,
        )

    def build_event_details(self) -> dict:

        return {
            "category": "GUARDRAIL_SECURITY",

            "stage": self.evaluation.stage.value,

            "policy_version": (
                self.evaluation.policy_version
            ),

            "decision": self.evaluation.decision.value,

            "checks": [
                {
                    "policy_id": check.policy_id.value,

                    "decision": check.decision.value,

                    "reason_code": check.reason_code.value,
                }
                for check in self.evaluation.checks
            ],
        }