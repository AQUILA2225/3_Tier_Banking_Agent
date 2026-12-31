"""Verify executor results against retained request-scoped evidence."""

from uuid import UUID

from app.agents.execution_state import (
    AgentExecutionState,
    ExecutionStatus,
)
from app.agents.tools.secure_tool_executor import ExecutedToolCall
from app.agents.tools.tool_execution_evidence import (
    ToolEvidenceSnapshot,
    ToolExecutionRecord,
    ToolExecutionState,
)
from app.schemas.agent_error import AgentErrorCode, AgentException
from app.schemas.agent_tool import AgentToolName
from app.schemas.agent_tool_result import ToolFailure, ToolSuccess


def _internal() -> AgentException:
    return AgentException(AgentErrorCode.INTERNAL_ERROR)


class ToolResultVerifier:
    """Accept only executor results backed by matching trusted evidence."""

    @staticmethod
    def verify(
        *,
        state: AgentExecutionState,
        expected_tool: AgentToolName,
        outcome: ExecutedToolCall,
    ) -> ExecutedToolCall:
        if (
            type(state) is not AgentExecutionState
            or state.status is not ExecutionStatus.RUNNING
            or type(expected_tool) is not AgentToolName
            or type(outcome) is not ExecutedToolCall
        ):
            raise _internal()

        context = state.context

        if (
            state.reconciliation_required
            or state.tool_budget.snapshot().active
            or state.tool_executor.execution_pending
            or state.tool_budget.used_calls < 1
        ):
            raise _internal()

        snapshot = state.evidence_snapshot()

        if (
            type(snapshot) is not ToolEvidenceSnapshot
            or snapshot.request_id != context.request_id
            or type(snapshot.records) is not tuple
            or type(snapshot.omitted_attempts) is not int
            or snapshot.omitted_attempts != 0
        ):
            raise _internal()

        # Validate the complete snapshot, not only the matching record.
        evidence_ids: set[UUID] = set()

        for record in snapshot.records:
            if (
                type(record) is not ToolExecutionRecord
                or type(record.evidence_id) is not UUID
                or record.evidence_id.int == 0
                or record.evidence_id in evidence_ids
                or record.request_id != context.request_id
                or record.user_id != context.user_id
                or record.conversation_id != context.conversation_id
            ):
                raise _internal()

            evidence_ids.add(record.evidence_id)

        matches = tuple(
            record
            for record in snapshot.records
            if record.evidence_id == outcome.evidence_id
        )

        if len(matches) != 1:
            raise _internal()

        record = matches[0]
        result = outcome.result

        if (
            type(outcome.evidence_id) is not UUID
            or outcome.evidence_id.int == 0
            or record.proposed_tool is not expected_tool
            or record.tool_name is not expected_tool
            or record.dispatched is not True
            or record.attempt_number is None
            or type(record.attempt_number) is not int
            or record.attempt_number < 1
            or record.error_code is not None
            or type(record.requires_reconciliation) is not bool
            or type(outcome.requires_reconciliation) is not bool
            or not isinstance(result, (ToolFailure, ToolSuccess))
            or record.result is None
            or type(record.result) is not type(result)
            or record.result != result
            or result.request_id != context.request_id
            or result.tool_name is not expected_tool
            or type(outcome.state) is not ToolExecutionState
            or record.state is not outcome.state
        ):
            raise _internal()

        if type(result) is ToolFailure:
            expected_state = (
                ToolExecutionState.UNCERTAIN
                if record.requires_reconciliation
                else ToolExecutionState.FAILED
            )
        else:
            expected_state = ToolExecutionState.SUCCEEDED

        if record.state is not expected_state:
            raise _internal()

        if expected_tool is AgentToolName.INITIATE_TRANSFER:
            if (
                record.requires_reconciliation is not True
                or outcome.requires_reconciliation is not True
                or type(record.operation_id) is not UUID
                or record.operation_id.int == 0
                or state.tool_executor.requires_reconciliation is not True
                or state.tool_executor.reconciliation_operation_id
                != record.operation_id
            ):
                raise _internal()
        elif (
            record.requires_reconciliation is not False
            or outcome.requires_reconciliation is not False
            or record.operation_id is not None
            or state.tool_executor.requires_reconciliation
            or state.tool_executor.reconciliation_operation_id is not None
        ):
            raise _internal()

        return outcome