"""Verify existing tool guardrail results before a banking tool can dispatch.

This is an internal, side-effect-free verification layer. The trusted executor
must supply the original proposal, an active budget reservation and the result
of its audited guardrail call. Verification alone is not evidence of auditing,
authorization, consent or safe financial execution.
"""
from dataclasses import dataclass, field

from app.agents.tools.tool_execution_budget import ToolAttempt
from app.agents.tools.tool_registry import ToolDefinition, get_tool_definition
from app.guardrails.config import DEFAULT_GUARDRAIL_CONFIG, GuardrailConfig
from app.guardrails.tool_guard import ToolGuard
from app.schemas.agent_error import AgentErrorCode, AgentException
from app.schemas.agent_tool import (
    AgentToolName, InitiateTransferArguments, ToolArguments,
)
from app.schemas.guardrail import (
    GuardrailCheckResult, GuardrailDecision, GuardrailEvaluationResult,
    GuardrailPolicyId, GuardrailReasonCode, GuardrailStage,
)


@dataclass(frozen=True, slots=True)
class ValidatedToolCall:
    """Verified typed arguments, not an execution or audit credential."""

    tool_name: AgentToolName
    arguments: ToolArguments = field(repr=False)
    completed_calls: int


_BASE_ALLOW_POLICIES = (
    GuardrailPolicyId.TOOL_ALLOWLIST,
    GuardrailPolicyId.FAIL_CLOSED,
    GuardrailPolicyId.TOOL_ARGUMENT_VALIDATION,
)


def _unavailable() -> AgentException:
    return AgentException(AgentErrorCode.GUARDRAIL_UNAVAILABLE)


def _verify_check(check: object, *, version: str) -> GuardrailCheckResult:
    if (
        type(check) is not GuardrailCheckResult
        or type(check.policy_id) is not GuardrailPolicyId
        or check.stage is not GuardrailStage.TOOL
        or type(check.policy_version) is not str
        or check.policy_version != version
        or type(check.reason_code) is not GuardrailReasonCode
        or check.decision not in (GuardrailDecision.ALLOW, GuardrailDecision.BLOCK)
        or type(check.decision) is not GuardrailDecision
    ):
        raise _unavailable()

    if check.decision is GuardrailDecision.ALLOW:
        if check.reason_code is not GuardrailReasonCode.VALIDATION_PASSED:
            raise _unavailable()
    elif check.reason_code in (
        GuardrailReasonCode.VALIDATION_PASSED,
        GuardrailReasonCode.CONFIRMATION_REQUIRED,
        GuardrailReasonCode.HUMAN_REVIEW_REQUIRED,
    ):
        raise _unavailable()
    return check


def _verify_evaluation(
    evaluation: object, *, version: str,
) -> tuple[GuardrailCheckResult, ...]:
    if (
        type(evaluation) is not GuardrailEvaluationResult
        or evaluation.stage is not GuardrailStage.TOOL
        or evaluation.policy_version != version
        or type(evaluation.policy_version) is not str
        or type(evaluation.decision) is not GuardrailDecision
        or evaluation.decision not in (GuardrailDecision.ALLOW, GuardrailDecision.BLOCK)
        or type(evaluation.checks) is not tuple
        or not 1 <= len(evaluation.checks) <= len(GuardrailPolicyId)
    ):
        raise _unavailable()
    checks = tuple(_verify_check(check, version=version) for check in evaluation.checks)
    if len({check.policy_id for check in checks}) != len(checks):
        raise _unavailable()
    blocked = any(check.decision is GuardrailDecision.BLOCK for check in checks)
    expected = GuardrailDecision.BLOCK if blocked else GuardrailDecision.ALLOW
    if evaluation.decision is not expected:
        raise _unavailable()
    return checks


def _reject_block(checks: tuple[GuardrailCheckResult, ...]) -> None:
    """Map an existing BLOCK to a safe agent error; never release arguments."""
    reasons = {check.reason_code for check in checks}
    if reasons & {
        GuardrailReasonCode.GUARDRAIL_UNAVAILABLE,
        GuardrailReasonCode.AUDIT_FAILURE,
    }:
        raise _unavailable()
    if GuardrailReasonCode.TOOL_CALL_LIMIT_EXCEEDED in reasons:
        raise AgentException(AgentErrorCode.RATE_LIMIT_EXCEEDED)
    if reasons & {
        GuardrailReasonCode.INVALID_TOOL_ARGUMENTS,
        GuardrailReasonCode.TOOL_ARGUMENTS_TOO_LARGE,
    }:
        raise AgentException(AgentErrorCode.INVALID_LLM_RESPONSE)
    raise AgentException(AgentErrorCode.ACCESS_DENIED)


def _same_arguments(
    supplied: ToolArguments, canonical: ToolArguments,
) -> bool:
    """Compare exact typed fields; model_construct/model_copy can bypass validation."""
    model = type(canonical)
    if type(supplied) is not model:
        return False
    fields = set(model.model_fields)
    if (
        set(vars(supplied)) != fields
        or set(vars(canonical)) != fields
        or supplied.model_extra is not None
        or canonical.model_extra is not None
    ):
        return False
    for name in fields:
        actual = getattr(supplied, name)
        expected = getattr(canonical, name)
        if type(actual) is not type(expected) or actual != expected:
            return False
    return True


def validate_tool_call_result(
    *,
    tool_name: object,
    arguments_json: object,
    attempt: ToolAttempt,
    evaluation: object,
    arguments: object,
    config: GuardrailConfig = DEFAULT_GUARDRAIL_CONFIG,
) -> ValidatedToolCall:
    """Verify the result of a trusted guardrail call against the original proposal.

    This function does NOT call evaluate_tool/evaluate_tool_audited, and does
    not perform persistence or dispatch. Only trusted orchestration can supply
    the actual reservation and guardrail result. Reuse the same config for the
    budget, audited evaluator and verifier.
    """
    try:
        if (
            not isinstance(config, GuardrailConfig)
            or type(config.max_tool_calls) is not int
            or config.max_tool_calls <= 0
            or type(attempt) is not ToolAttempt
            or type(attempt.completed_calls) is not int
            or not 0 <= attempt.completed_calls < config.max_tool_calls
        ):
            raise _unavailable()

        checks = _verify_evaluation(evaluation, version=config.policy_version)

        if evaluation.decision is GuardrailDecision.BLOCK:
            if arguments is not None:
                raise _unavailable()
            _reject_block(checks)

        # No ALLOW can admit an enum object, arbitrary string or wrong payload.
        if type(tool_name) is not str or type(arguments_json) is not str:
            raise _unavailable()
        try:
            name = AgentToolName(tool_name)
        except ValueError:
            raise _unavailable() from None

        definition = get_tool_definition(name)
        if (
            type(definition) is not ToolDefinition
            or definition.name is not name
            or type(arguments) is not definition.argument_model
        ):
            raise _unavailable()

        expected_policies = _BASE_ALLOW_POLICIES
        if (
            name is AgentToolName.INITIATE_TRANSFER
            and type(arguments) is InitiateTransferArguments
            and arguments.description is not None
        ):
            # The existing service checks GR002 then GR003 and returns GR003
            # as its successful combined description check.
            expected_policies += (GuardrailPolicyId.SENSITIVE_INFORMATION,)

        if tuple(check.policy_id for check in checks) != expected_policies:
            raise _unavailable()

        # Reuse the existing bounded strict JSON parser and schema validation
        # against the original wire payload, not model_dump of supplied data.
        # This pure recheck is not a replacement for audited evaluation.
        check, canonical = ToolGuard(config=config).validate_arguments(
            tool_name, arguments_json,
        )
        check = _verify_check(check, version=config.policy_version)
        if (
            check.policy_id is not GuardrailPolicyId.TOOL_ARGUMENT_VALIDATION
            or check.decision is not GuardrailDecision.ALLOW
            or type(canonical) is not definition.argument_model
            or not _same_arguments(arguments, canonical)
        ):
            raise _unavailable()

        return ValidatedToolCall(
            tool_name=name, arguments=canonical,
            completed_calls=attempt.completed_calls,
        )
    except AgentException:
        raise
    except Exception:
        raise _unavailable() from None
