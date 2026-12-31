"""Backend-only request-scoped agent execution state."""

from copy import deepcopy
from dataclasses import dataclass, field
from enum import Enum

from pydantic import TypeAdapter, ValidationError

from app.agents.llm.deadline import ExecutionDeadline
from app.agents.llm.retry_policy import LLMCallBudget
from app.agents.tools.secure_tool_executor import SecureToolExecutor
from app.agents.tools.tool_authorization import ToolAuthorization
from app.agents.tools.tool_execution_budget import ToolExecutionBudget
from app.agents.tools.tool_execution_evidence import (
    ToolExecutionEvidence,
    ToolEvidenceSnapshot,
)
from app.guardrails.config import DEFAULT_GUARDRAIL_CONFIG
from app.schemas.agent_context import AgentExecutionContext
from app.schemas.agent_error import AgentErrorCode, AgentException
from app.schemas.agent_output import AgentOutput
from app.schemas.agent_tool_result import AgentToolResult


MAX_CLAIM_GENERATION = 9223372036854775807

_RESULT_ADAPTER = TypeAdapter(AgentToolResult)


class ExecutionStatus(str, Enum):
    INITIALIZED = "INITIALIZED"
    RUNNING = "RUNNING"
    OUTPUT_READY = "OUTPUT_READY"
    FAILED = "FAILED"


@dataclass(frozen=True, slots=True, repr=False)
class AgentExecutionState:
    """Internal state, never constructed from model payloads.

    The authorization, executor, budget and evidence objects must
    belong to the same authenticated request.
    """

    authorization: ToolAuthorization
    claim_generation: int
    message: str

    deadline: ExecutionDeadline
    llm_budget: LLMCallBudget
    tool_budget: ToolExecutionBudget
    evidence: ToolExecutionEvidence
    tool_executor: SecureToolExecutor

    _status: ExecutionStatus = field(
        default=ExecutionStatus.INITIALIZED,
        init=False,
    )

    _tool_results: tuple[AgentToolResult, ...] = field(
        default=(),
        init=False,
    )

    _candidate_output: AgentOutput | None = field(
        default=None,
        init=False,
    )

    _reconciliation_required: bool = field(
        default=False,
        init=False,
    )

    def __post_init__(self) -> None:
        if type(self.authorization) is not ToolAuthorization:
            raise AgentException(AgentErrorCode.ACCESS_DENIED)

        self.authorization.validate_context(
            self.authorization.context
        )

        if (
            type(self.claim_generation) is not int
            or not 1 <= self.claim_generation <= MAX_CLAIM_GENERATION
        ):
            raise AgentException(AgentErrorCode.INVALID_REQUEST)

        if (
            type(self.message) is not str
            or not self.message.strip()
            or len(self.message)
            > DEFAULT_GUARDRAIL_CONFIG.max_input_length
            or "\x00" in self.message
        ):
            raise AgentException(AgentErrorCode.INVALID_REQUEST)

        if (
            type(self.deadline) is not ExecutionDeadline
            or type(self.llm_budget) is not LLMCallBudget
            or type(self.tool_budget) is not ToolExecutionBudget
            or type(self.evidence) is not ToolExecutionEvidence
            or type(self.tool_executor) is not SecureToolExecutor
        ):
            raise AgentException(AgentErrorCode.INTERNAL_ERROR)

        if not self.tool_executor.owns_execution_resources(
            authorization=self.authorization,
            tool_budget=self.tool_budget,
            evidence=self.evidence,
        ):
            raise AgentException(AgentErrorCode.INTERNAL_ERROR)

        snapshot = self.evidence.snapshot(
            context=self.context
        )

        if (
            snapshot.request_id != self.context.request_id
            or snapshot.records
            or snapshot.omitted_attempts != 0
            or self.llm_budget.used_calls != 0
            or self.tool_budget.used_calls != 0
            or self.tool_budget.snapshot().active
            or self.tool_executor.execution_pending
        ):
            raise AgentException(AgentErrorCode.INTERNAL_ERROR)

    @property
    def context(self) -> AgentExecutionContext:
        context = self.authorization.context
        self.authorization.validate_context(context)
        return context

    @property
    def status(self) -> ExecutionStatus:
        return self._status

    @property
    def tool_results(self) -> tuple[AgentToolResult, ...]:
        return deepcopy(self._tool_results)

    @property
    def candidate_output(self) -> AgentOutput | None:
        return deepcopy(self._candidate_output)

    @property
    def reconciliation_required(self) -> bool:
        return self._reconciliation_required

    def evidence_snapshot(self) -> ToolEvidenceSnapshot:
        return self.evidence.snapshot(
            context=self.context
        )

    def _require_status(
        self,
        expected: ExecutionStatus,
    ) -> None:
        if self._status is not expected:
            raise AgentException(AgentErrorCode.INTERNAL_ERROR)

    def start(self) -> None:
        self._require_status(ExecutionStatus.INITIALIZED)

        self.tool_budget.ensure_deadline()

        object.__setattr__(
            self,
            "_status",
            ExecutionStatus.RUNNING,
        )

    def record_tool_result(
        self,
        result: AgentToolResult,
    ) -> None:
        """Retain a result returned by the trusted executor."""

        self._require_status(ExecutionStatus.RUNNING)

        try:
            validated = _RESULT_ADAPTER.validate_python(
                result,
                strict=True,
            )
        except (ValidationError, ValueError, TypeError):
            raise AgentException(
                AgentErrorCode.INTERNAL_ERROR
            ) from None

        if validated.request_id != self.context.request_id:
            raise AgentException(AgentErrorCode.ACCESS_DENIED)

        budget = self.tool_budget.snapshot()

        if (
            budget.active
            or len(self._tool_results) >= budget.used_calls
            or len(self._tool_results) >= budget.max_calls
        ):
            raise AgentException(AgentErrorCode.INTERNAL_ERROR)

        object.__setattr__(
            self,
            "_tool_results",
            self._tool_results + (deepcopy(validated),),
        )

    def set_candidate_output(
        self,
        output: AgentOutput,
    ) -> None:
        """Store structured output without approving a final response."""

        self._require_status(ExecutionStatus.RUNNING)

        if self._reconciliation_required:
            raise AgentException(AgentErrorCode.INTERNAL_ERROR)

        if self.tool_budget.snapshot().active:
            raise AgentException(AgentErrorCode.INTERNAL_ERROR)

        if self.tool_executor.execution_pending:
            raise AgentException(AgentErrorCode.INTERNAL_ERROR)

        if type(output) is not AgentOutput:
            raise AgentException(
                AgentErrorCode.INVALID_LLM_RESPONSE
            )

        try:
            validated = AgentOutput.model_validate(
                output.model_dump(),
                strict=True,
            )
        except (ValidationError, ValueError, TypeError):
            raise AgentException(
                AgentErrorCode.INVALID_LLM_RESPONSE
            ) from None

        self.tool_budget.ensure_deadline()

        object.__setattr__(
            self,
            "_candidate_output",
            deepcopy(validated),
        )

        # A tool proposal is not a final response.
        # Keep the state RUNNING so the orchestration loop
        # can execute the proposed tool in the next step.
        if validated.tool_call is None:
            object.__setattr__(
                self,
                "_status",
                ExecutionStatus.OUTPUT_READY,
            )

    def mark_reconciliation_required(self) -> None:
        """Conservatively retain unresolved execution status."""

        object.__setattr__(
            self,
            "_reconciliation_required",
            True,
        )

        self.fail()

    def fail(self) -> None:
        """Terminate execution without discarding evidence."""

        object.__setattr__(
            self,
            "_candidate_output",
            None,
        )

        object.__setattr__(
            self,
            "_status",
            ExecutionStatus.FAILED,
        )