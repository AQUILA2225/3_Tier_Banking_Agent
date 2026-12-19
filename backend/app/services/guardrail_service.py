import logging
from uuid import UUID

from app.guardrails.config import (
    DEFAULT_GUARDRAIL_CONFIG,
    GuardrailConfig,
)
from app.guardrails.input_guard import InputGuard
from app.guardrails.output_guard import OutputGuard
from app.guardrails.privacy_guard import PrivacyGuard
from app.guardrails.prompt_guard import PromptGuard
from app.guardrails.scope_guard import ScopeGuard
from app.guardrails.tool_guard import ToolGuard
from app.guardrails.transaction_policy import (
    TransactionSafetyPolicy,
)
from app.schemas.agent_output import AgentResponseType
from app.schemas.agent_tool import (
    InitiateTransferArguments,
    ToolArguments,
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

from app.services.guardrail_audit_service import (
    GuardrailAuditError,
    GuardrailAuditService,
)

logger = logging.getLogger(__name__)


class GuardrailService:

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

        self.input_guard = InputGuard(config=config)
        self.prompt_guard = PromptGuard(config=config)
        self.privacy_guard = PrivacyGuard(config=config)
        self.scope_guard = ScopeGuard(config=config)
        self.output_guard = OutputGuard(config=config)
        self.tool_guard = ToolGuard(config=config)

        self.transaction_policy = TransactionSafetyPolicy(
            config=config
        )

    def _aggregate(
        self,
        stage: GuardrailStage,
        checks: list[GuardrailCheckResult],
    ) -> GuardrailEvaluationResult:

        decision = max(
            (check.decision for check in checks),
            key=self._DECISION_PRIORITY.__getitem__,
        )

        return GuardrailEvaluationResult(
            stage=stage,
            decision=decision,
            policy_version=self.config.policy_version,
            checks=tuple(checks),
        )

    def _fail_closed(
        self,
        stage: GuardrailStage,
    ) -> GuardrailEvaluationResult:

        check = GuardrailCheckResult(
            policy_id=GuardrailPolicyId.FAIL_CLOSED,
            stage=stage,
            decision=GuardrailDecision.BLOCK,
            reason_code=(
                GuardrailReasonCode.GUARDRAIL_UNAVAILABLE
            ),
            policy_version=self.config.policy_version,
        )

        return self._aggregate(stage, [check])

    def _verify_check(
        self,
        check: GuardrailCheckResult,
        *,
        policy_id: GuardrailPolicyId,
        stage: GuardrailStage,
    ) -> None:

        if not isinstance(check, GuardrailCheckResult):
            raise ValueError("Invalid guardrail result.")

        if (
            check.policy_id != policy_id
            or check.stage != stage
            or check.policy_version
            != self.config.policy_version
        ):
            raise ValueError(
                "Unexpected guardrail result metadata."
            )

        if check.decision not in {
            GuardrailDecision.ALLOW,
            GuardrailDecision.BLOCK,
        }:
            raise ValueError(
                "Unexpected guardrail decision."
            )

    def evaluate_input(
        self,
        message: object,
    ) -> GuardrailEvaluationResult:

        stage = GuardrailStage.INPUT

        checks = []

        try:

            validators = (
                (
                    GuardrailPolicyId.INPUT_VALIDATION,
                    self.input_guard.validate,
                ),
                (
                    GuardrailPolicyId.PROMPT_INJECTION,
                    self.prompt_guard.validate,
                ),
                (
                    GuardrailPolicyId.SENSITIVE_INFORMATION,
                    self.privacy_guard.validate,
                ),
                (
                    GuardrailPolicyId.BANKING_SCOPE,
                    self.scope_guard.validate,
                ),
            )

            for policy_id, validator in validators:

                check = validator(message)

                self._verify_check(
                    check,
                    policy_id=policy_id,
                    stage=stage,
                )

                checks.append(check)

                if check.decision == GuardrailDecision.BLOCK:
                    break

            return self._aggregate(stage, checks)

        except Exception:

            return self._fail_closed(stage)

    def evaluate_output(
        self,
        output: object,
        *,
        trusted_response_types: frozenset[
            AgentResponseType
        ] = frozenset(),
    ) -> GuardrailEvaluationResult:

        stage = GuardrailStage.OUTPUT

        checks = []

        try:

            privacy_check = self.privacy_guard.validate(
                output,
                stage=stage,
            )

            self._verify_check(
                privacy_check,
                policy_id=(
                    GuardrailPolicyId.SENSITIVE_INFORMATION
                ),
                stage=stage,
            )

            checks.append(privacy_check)

            if (
                privacy_check.decision
                == GuardrailDecision.BLOCK
            ):
                return self._aggregate(stage, checks)

            output_check = self.output_guard.validate(
                output,
                trusted_response_types=trusted_response_types,
            )

            self._verify_check(
                output_check,
                policy_id=GuardrailPolicyId.OUTPUT_VALIDATION,
                stage=stage,
            )

            checks.append(output_check)

            return self._aggregate(stage, checks)

        except Exception:

            return self._fail_closed(stage)

    def _evaluate_tool_description(
        self,
        description: str,
    ) -> GuardrailCheckResult:

        stage = GuardrailStage.TOOL

        checks = (
            (
                GuardrailPolicyId.PROMPT_INJECTION,
                self.prompt_guard.validate,
            ),
            (
                GuardrailPolicyId.SENSITIVE_INFORMATION,
                self.privacy_guard.validate,
            ),
        )

        for policy_id, validator in checks:

            result = validator(description)

            self._verify_check(
                result,
                policy_id=policy_id,
                stage=GuardrailStage.INPUT,
            )

            if result.decision == GuardrailDecision.BLOCK:

                return GuardrailCheckResult(
                    policy_id=result.policy_id,
                    stage=stage,
                    decision=GuardrailDecision.BLOCK,
                    reason_code=result.reason_code,
                    policy_version=self.config.policy_version,
                )

        return GuardrailCheckResult(
            policy_id=GuardrailPolicyId.SENSITIVE_INFORMATION,
            stage=stage,
            decision=GuardrailDecision.ALLOW,
            reason_code=GuardrailReasonCode.VALIDATION_PASSED,
            policy_version=self.config.policy_version,
        )

    def evaluate_tool(
        self,
        tool_name: object,
        arguments_json: object,
        *,
        completed_calls: object,
    ) -> tuple[
        GuardrailEvaluationResult,
        ToolArguments | None,
    ]:

        stage = GuardrailStage.TOOL

        checks = []

        try:

            name_check = self.tool_guard.validate_tool_name(
                tool_name
            )

            self._verify_check(
                name_check,
                policy_id=GuardrailPolicyId.TOOL_ALLOWLIST,
                stage=stage,
            )

            checks.append(name_check)

            if name_check.decision == GuardrailDecision.BLOCK:

                return self._aggregate(stage, checks), None

            limit_check = self.tool_guard.validate_call_limit(
                completed_calls
            )

            self._verify_check(
                limit_check,
                policy_id=GuardrailPolicyId.FAIL_CLOSED,
                stage=stage,
            )

            checks.append(limit_check)

            if limit_check.decision == GuardrailDecision.BLOCK:

                return self._aggregate(stage, checks), None

            argument_check, arguments = (
                self.tool_guard.validate_arguments(
                    tool_name,
                    arguments_json,
                )
            )

            self._verify_check(
                argument_check,
                policy_id=(
                    GuardrailPolicyId.TOOL_ARGUMENT_VALIDATION
                ),
                stage=stage,
            )

            checks.append(argument_check)

            if (
                argument_check.decision
                == GuardrailDecision.BLOCK
            ):

                return self._aggregate(stage, checks), None

            if not isinstance(arguments, ToolArguments):

                return self._fail_closed(stage), None

            if (
                isinstance(
                    arguments,
                    InitiateTransferArguments,
                )
                and arguments.description is not None
            ):

                description_check = (
                    self._evaluate_tool_description(
                        arguments.description
                    )
                )

                checks.append(description_check)

                if (
                    description_check.decision
                    == GuardrailDecision.BLOCK
                ):

                    return self._aggregate(stage, checks), None

            return self._aggregate(stage, checks), arguments

        except Exception:

            return self._fail_closed(stage), None

    def evaluate_transaction(
        self,
        context: TransactionSafetyContext,
    ) -> GuardrailEvaluationResult:

        stage = GuardrailStage.TRANSACTION

        try:

            result = self.transaction_policy.evaluate(
                context
            )

            if not isinstance(
                result,
                GuardrailEvaluationResult,
            ):
                return self._fail_closed(stage)

            if (
                result.stage != stage
                or result.policy_version
                != self.config.policy_version
            ):
                return self._fail_closed(stage)

            required_policies = {
                GuardrailPolicyId.ACCOUNT_OWNERSHIP,
                GuardrailPolicyId.EXPLICIT_CONFIRMATION,
                GuardrailPolicyId.TRANSACTION_VALIDATION,
                GuardrailPolicyId.FRAUD_PROTECTION,
                GuardrailPolicyId.HUMAN_REVIEW,
            }

            actual_policies = {
                check.policy_id
                for check in result.checks
            }

            if actual_policies != required_policies:
                return self._fail_closed(stage)

            return result

        except Exception:

            return self._fail_closed(stage)

    def _audit_failure(
        self,
        stage: GuardrailStage,
    ) -> GuardrailEvaluationResult:
        return self._aggregate(stage, [GuardrailCheckResult(
            policy_id=GuardrailPolicyId.AUDITABILITY,
            stage=stage,
            decision=GuardrailDecision.BLOCK,
            reason_code=GuardrailReasonCode.AUDIT_FAILURE,
            policy_version=self.config.policy_version,
        )])

    def _audit_evaluation(
        self,
        evaluation: GuardrailEvaluationResult,
        *,
        stage: GuardrailStage,
        user_id: UUID | None,
        request_id: UUID | None,
    ) -> GuardrailEvaluationResult:
        try:
            if evaluation.stage != stage:
                raise ValueError("Unexpected audit stage.")
            record = GuardrailAuditService.build_record(
                evaluation,
                user_id=user_id,
                request_id=request_id,
            )
            event_id = GuardrailAuditService.record_independent(record)
            if event_id != record.event_id:
                raise RuntimeError("Unexpected audit event ID.")
            return evaluation
        except GuardrailAuditError:
            # Persistence service already emits a safe failure log.
            return self._audit_failure(stage)
        except Exception:
            logger.error("GUARDRAIL_AUDIT_FAILED")
            return self._audit_failure(stage)

    def evaluate_input_audited(
        self,
        message: object,
        *,
        user_id: UUID | None = None,
        request_id: UUID | None = None,
    ) -> GuardrailEvaluationResult:
        """Evaluate and audit outside a banking write transaction."""
        return self._audit_evaluation(
            self.evaluate_input(message),
            stage=GuardrailStage.INPUT,
            user_id=user_id,
            request_id=request_id,
        )

    def evaluate_output_audited(
        self,
        output: object,
        *,
        trusted_response_types: frozenset[AgentResponseType] = frozenset(),
        user_id: UUID | None = None,
        request_id: UUID | None = None,
    ) -> GuardrailEvaluationResult:
        """Evaluate and audit before releasing an agent response."""
        return self._audit_evaluation(
            self.evaluate_output(
                output, trusted_response_types=trusted_response_types,
            ),
            stage=GuardrailStage.OUTPUT,
            user_id=user_id,
            request_id=request_id,
        )

    def evaluate_tool_audited(
        self,
        tool_name: object,
        arguments_json: object,
        *,
        completed_calls: object,
        user_id: UUID | None = None,
        request_id: UUID | None = None,
    ) -> tuple[GuardrailEvaluationResult, ToolArguments | None]:
        """Release validated arguments only after successful auditing."""
        evaluation, arguments = self.evaluate_tool(
            tool_name, arguments_json, completed_calls=completed_calls,
        )
        result = self._audit_evaluation(
            evaluation,
            stage=GuardrailStage.TOOL,
            user_id=user_id,
            request_id=request_id,
        )
        return result, arguments if result.is_allowed else None
