"""Mandatory audited admission of model-proposed banking tools.

Construct one instance per authenticated agent request. Use the context
manager around subsequent synchronous/asynchronous executor work; never
release the scope while a banking worker is still running.
"""
import logging
from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, field
from uuid import UUID

from app.agents.tools.tool_authorization import ToolAuthorization
from app.agents.tools.tool_call_validation import (
    ValidatedToolCall, _verify_evaluation, validate_tool_call_result,
)
from app.agents.tools.tool_execution_budget import (
    ToolBudgetSnapshot, ToolExecutionBudget,
)
from app.agents.tools.tool_registry import ToolDefinition
from app.agents.tools.tool_execution_evidence import ToolExecutionEvidence, ToolEvidenceSnapshot
from app.schemas.agent_context import AgentExecutionContext
from app.schemas.agent_error import AgentErrorCode, AgentException
from app.schemas.guardrail import (
    GuardrailCheckResult, GuardrailDecision, GuardrailEvaluationResult,
    GuardrailPolicyId, GuardrailReasonCode, GuardrailStage,
)
from app.services.guardrail_audit_service import GuardrailAuditService
from app.services.guardrail_service import GuardrailService


logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class AuditedToolCall:
    """Internal admission metadata; not a durable authorization credential."""

    context: AgentExecutionContext = field(repr=False)
    validated_call: ValidatedToolCall = field(repr=False)
    definition: ToolDefinition = field(repr=False)


class AuditedToolValidator:
    """Own one tool budget and one mandatory audited validation path."""

    __slots__ = ("_authorization", "_guardrails", "_config", "_budget", "_evidence")

    def __init__(
        self,
        *,
        authorization: ToolAuthorization,
        check_deadline: Callable[[], None],
        guardrails: GuardrailService,
        budget: ToolExecutionBudget | None = None,
        evidence: ToolExecutionEvidence | None = None,
    ) -> None:
        # Trusted composition only; never accept a model-provided evaluator.
        if type(authorization) is not ToolAuthorization:
            raise AgentException(AgentErrorCode.ACCESS_DENIED)
        
        if type(guardrails) is not GuardrailService:
            raise AgentException(AgentErrorCode.GUARDRAIL_UNAVAILABLE)
        
        if not callable(check_deadline):
            raise AgentException(AgentErrorCode.INTERNAL_ERROR)
        
        authorization.validate_context(authorization.context)
        
        if (budget is None) != (evidence is None):
            raise AgentException(AgentErrorCode.INTERNAL_ERROR)

        
        self._authorization = authorization
        self._guardrails = guardrails
        self._config = guardrails.config
        
        if budget is None:
            budget = ToolExecutionBudget(
                authorization=authorization,
                check_deadline=check_deadline,
                config=self._config,
            )
            
            evidence = ToolExecutionEvidence(
                authorization=authorization,
                max_calls=budget.max_calls,
            )
            
        else:
            if(
                type(budget) is not ToolExecutionBudget
                or type(evidence) is not ToolExecutionEvidence
            ):
                raise AgentException(AgentErrorCode.INTERNAL_ERROR)
            
            budget_snapshot = budget.snapshot()
            evidence_snapshot = evidence.snapshot(
                context=authorization.context,
            )
            
            if (
                budget_snapshot.used_calls != 0
                or budget_snapshot.active
                or budget_snapshot.max_calls != self._config.max_tool_calls
                or evidence_snapshot.request_id
                != authorization.context.request_id
                or evidence_snapshot.records
                or evidence_snapshot.omitted_attempts != 0
            ):
                raise AgentException(AgentErrorCode.INTERNAL_ERROR)
        
        self._budget = budget
        self._evidence = evidence
        
    @property
    def execution_budget(self) -> ToolExecutionBudget:
        """Return this validator's canonical request-scoped budget."""
        return self._budget

    @property
    def execution_evidence(self) -> ToolExecutionEvidence:
        """Return this validator's canonical request-scoped evidence ledger."""
        return self._evidence

    def evidence_snapshot(self, *, context: AgentExecutionContext) -> ToolEvidenceSnapshot:
        """Backend-only evidence for the original authenticated request."""
        return self._evidence.snapshot(context=context)

    def snapshot(self) -> ToolBudgetSnapshot:
        return self._budget.snapshot()

    def ensure_deadline(self) -> None:
        self._budget.ensure_deadline()

    def _audit_denial(
        self,
        error: AgentException,
        *,
        user_id: UUID | None,
        request_id: UUID | None,
    ) -> None:
        """Persist a separate, truthful BLOCK for a denial outside evaluation.

        Existing GR013 reason codes have no dedicated busy or deadline code.
        These and unexpected verification failures use the generic
        GUARDRAIL_UNAVAILABLE reason; the original safe error is preserved if
        persistence succeeds. Never copy untrusted proposal text or IDs.
        """
        reason = GuardrailReasonCode.GUARDRAIL_UNAVAILABLE
        if error.code == AgentErrorCode.ACCESS_DENIED.value:
            reason = GuardrailReasonCode.UNAUTHORIZED_ACCESS
        elif error.code == AgentErrorCode.RATE_LIMIT_EXCEEDED.value:
            reason = GuardrailReasonCode.TOOL_CALL_LIMIT_EXCEEDED

        try:
            check = GuardrailCheckResult(
                policy_id=GuardrailPolicyId.FAIL_CLOSED,
                stage=GuardrailStage.TOOL,
                decision=GuardrailDecision.BLOCK,
                reason_code=reason,
                policy_version=self._config.policy_version,
            )
            evaluation = GuardrailEvaluationResult(
                stage=GuardrailStage.TOOL,
                decision=GuardrailDecision.BLOCK,
                policy_version=self._config.policy_version,
                checks=(check,),
            )
            record = GuardrailAuditService.build_record(
                evaluation, user_id=user_id, request_id=request_id,
            )
            event_id = GuardrailAuditService.record_independent(record)
            if type(event_id) is not UUID or event_id != record.event_id:
                raise RuntimeError("Unexpected audit event ID.")
        except Exception:
            logger.error("TOOL_DENIAL_AUDIT_FAILED")
            raise AgentException(AgentErrorCode.GUARDRAIL_UNAVAILABLE) from None

    @contextmanager
    def validate(
        self,
        *,
        context: AgentExecutionContext,
        tool_name: object,
        arguments_json: object,
    ) -> Iterator[AuditedToolCall]:
        """Yield only after audit, verification, authorization and deadline checks.

        Every admitted proposal is evaluated through evaluate_tool_audited.
        A prior or subsequent denial is recorded separately. A guardrail
        ALLOW event means the guardrail evaluation passed, not that money
        moved or that downstream authorization/dispatch succeeded.
        """
        # A rejected context must never supply actor/request attribution.
        try:
            self._authorization.validate_context(context)
        except AgentException as error:
            self._audit_denial(error, user_id=None, request_id=None)
            raise

        user_id, request_id = context.user_id, context.request_id

        # ExitStack keeps the actual budget scope open through downstream work.
        # Handle admission errors separately from exceptions after yielding.
        with ExitStack() as stack:
            try:
                attempt = stack.enter_context(self._budget.attempt(context=context))
            except AgentException as error:
                self._audit_denial(error, user_id=user_id, request_id=request_id)
                raise

            try:
                if self._guardrails.config is not self._config:
                    raise AgentException(AgentErrorCode.GUARDRAIL_UNAVAILABLE)
                outcome = self._guardrails.evaluate_tool_audited(
                    tool_name, arguments_json,
                    completed_calls=attempt.completed_calls,
                    user_id=user_id, request_id=request_id,
                )
                if type(outcome) is not tuple or len(outcome) != 2:
                    raise AgentException(AgentErrorCode.GUARDRAIL_UNAVAILABLE)
                evaluation, arguments = outcome
            except Exception:
                error = AgentException(AgentErrorCode.GUARDRAIL_UNAVAILABLE)
                self._audit_denial(error, user_id=user_id, request_id=request_id)
                raise error from None

            try:
                validated = validate_tool_call_result(
                    tool_name=tool_name, arguments_json=arguments_json,
                    attempt=attempt, evaluation=evaluation, arguments=arguments,
                    config=self._config,
                )
            except AgentException as error:
                # The trusted audited API has already recorded ordinary BLOCK
                # results. Its GR014/AUDIT_FAILURE sentinel means persistence
                # failed: never retry or promote it to ALLOW.
                well_formed_block = False
                if (
                    type(evaluation) is GuardrailEvaluationResult
                    and evaluation.decision is GuardrailDecision.BLOCK
                    and arguments is None
                ):
                    try:
                        _verify_evaluation(
                            evaluation, version=self._config.policy_version,
                        )
                        well_formed_block = True
                    except Exception:
                        pass
                if not well_formed_block:
                    self._audit_denial(error, user_id=user_id, request_id=request_id)
                raise
            except Exception:
                error = AgentException(AgentErrorCode.GUARDRAIL_UNAVAILABLE)
                self._audit_denial(error, user_id=user_id, request_id=request_id)
                raise error from None

            try:
                definition = self._authorization.authorize_tool(
                    context=context, tool_name=validated.tool_name,
                )
                self._budget.ensure_deadline()
            except AgentException as error:
                # An evaluation ALLOW is not permission to dispatch. Record
                # the later access/deadline denial as a distinct BLOCK event.
                self._audit_denial(error, user_id=user_id, request_id=request_id)
                raise
            except Exception:
                error = AgentException(AgentErrorCode.GUARDRAIL_UNAVAILABLE)
                self._audit_denial(error, user_id=user_id, request_id=request_id)
                raise error from None

            yield AuditedToolCall(
                context=context, validated_call=validated, definition=definition,
            )
