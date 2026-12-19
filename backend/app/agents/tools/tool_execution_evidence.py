"""Bounded backend-only, request-scoped tool execution evidence.

Evidence describes dispatch and validated handler results, not delivery,
database commit proof, customer confirmation or financial settlement.
Never deserialize evidence from a model or expose the ledger to the LLM.
"""
from collections.abc import Iterator
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import dataclass, field, replace
from enum import Enum
from threading import Lock
from uuid import UUID, uuid4

from app.agents.tools.tool_authorization import ToolAuthorization
from app.schemas.agent_context import AgentExecutionContext
from app.schemas.agent_error import AgentErrorCode, AgentException
from app.schemas.agent_tool import AgentToolName
from app.schemas.agent_tool_result import ToolSuccess, ToolFailure

# Reserve bounded space for admission denials in addition to the tool budget.
_EXTRA_RECORDS = 32
_MAX_OMITTED = 2**63 - 1


class ToolExecutionState(str, Enum):
    ATTEMPTED = "ATTEMPTED"
    BLOCKED = "BLOCKED"
    DISPATCHED = "DISPATCHED"
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"
    UNCERTAIN = "UNCERTAIN"


@dataclass(frozen=True, slots=True)
class ToolExecutionRecord:
    evidence_id: UUID
    request_id: UUID
    conversation_id: UUID = field(repr=False)
    user_id: UUID = field(repr=False)
    proposed_tool: AgentToolName | None
    state: ToolExecutionState = ToolExecutionState.ATTEMPTED
    attempt_number: int | None = None
    tool_name: AgentToolName | None = None
    dispatched: bool = False
    operation_id: UUID | None = field(default=None, repr=False)
    requires_reconciliation: bool = False
    result: ToolSuccess | ToolFailure | None = field(default=None, repr=False)
    error_code: AgentErrorCode | None = None


@dataclass(frozen=True, slots=True)
class ToolEvidenceSnapshot:
    request_id: UUID
    records: tuple[ToolExecutionRecord, ...] = field(repr=False)
    omitted_attempts: int = 0


def _internal() -> AgentException:
    return AgentException(AgentErrorCode.INTERNAL_ERROR)


def _safe_error(error: BaseException | None) -> AgentErrorCode:
    if isinstance(error, AgentException):
        try:
            return AgentErrorCode(error.code)
        except (ValueError, TypeError):
            pass
    return AgentErrorCode.INTERNAL_ERROR


def _known_name(value: object) -> AgentToolName | None:
    if type(value) is str:
        try:
            return AgentToolName(value)
        except ValueError:
            pass
    return None


class ToolExecutionEvidence:
    """One ledger per audited validator, shared by its dispatchers.

    All state changes are internal to the dispatcher attempt scope. A full
    ledger cannot admit a new dispatch, but existing evidence is not evicted.
    Invalid/foreign contexts do not acquire evidence or read another ledger.
    """
    __slots__ = ("_authorization", "_limit", "_records", "_omitted", "_lock")

    def __init__(self, *, authorization: ToolAuthorization, max_calls: int):
        if type(authorization) is not ToolAuthorization:
            raise _internal()
        authorization.validate_context(authorization.context)
        if type(max_calls) is not int or max_calls < 1:
            raise _internal()
        self._authorization = authorization
        self._limit = max_calls + _EXTRA_RECORDS
        self._records: dict[UUID, ToolExecutionRecord] = {}
        self._omitted = 0
        self._lock = Lock()

    def snapshot(self, *, context: AgentExecutionContext) -> ToolEvidenceSnapshot:
        self._authorization.validate_context(context)
        with self._lock:
            # Defensive copy: even low-level mutation of a returned model
            # cannot modify the ledger's retained result.
            return ToolEvidenceSnapshot(
                request_id=context.request_id,
                records=tuple(deepcopy(tuple(self._records.values()))),
                omitted_attempts=self._omitted,
            )

    @contextmanager
    def attempt(self, *, context: AgentExecutionContext, tool_name: object) -> Iterator["_EvidenceAttempt | None"]:
        try:
            self._authorization.validate_context(context)
        except AgentException:
            # The existing audited validator must still handle the denial.
            yield None
            return

        token = None
        with self._lock:
            if len(self._records) >= self._limit:
                self._omitted = min(self._omitted + 1, _MAX_OMITTED)
            else:
                evidence_id = uuid4()
                self._records[evidence_id] = ToolExecutionRecord(
                    evidence_id=evidence_id, request_id=context.request_id,
                    conversation_id=context.conversation_id, user_id=context.user_id,
                    proposed_tool=_known_name(tool_name),
                )
                token = _EvidenceAttempt(self, evidence_id, context)

        if token is None:
            yield None
            return

        try:
            yield token
        except BaseException as error:
            token.finish(error)
            raise
        finally:
            token.finish(None)


class _EvidenceAttempt:
    """Private one-shot state transition capability, not an authorization token."""

    __slots__ = ("_ledger", "_id", "_context", "_admitted", "_operation")

    def __init__(self, ledger, evidence_id, context):
        self._ledger = ledger
        self._id = evidence_id
        self._context = context
        self._admitted = None
        self._operation = None

    def admit(self, admitted_call) -> None:
        from app.agents.tools.audited_tool_validation import AuditedToolCall
        from app.agents.tools.tool_call_validation import ValidatedToolCall

        with self._ledger._lock:
            record = self._ledger._records[self._id]
            if (
                record.state is not ToolExecutionState.ATTEMPTED
                or self._admitted is not None
                or type(admitted_call) is not AuditedToolCall
                or admitted_call.context is not self._context
                or type(admitted_call.validated_call) is not ValidatedToolCall
            ):
                raise _internal()
            call = admitted_call.validated_call
            if (
                type(call.tool_name) is not AgentToolName
                or call.tool_name is not record.proposed_tool
                or type(call.completed_calls) is not int
                or call.completed_calls < 0
            ):
                raise _internal()
            self._ledger._records[self._id] = replace(
                record, attempt_number=call.completed_calls + 1, tool_name=call.tool_name,
            )
            self._admitted = admitted_call

    def mark_dispatched(self, operation=None) -> None:
        from app.agents.tools.financial_mutation_guard import TrustedTransferOperation

        with self._ledger._lock:
            record = self._ledger._records[self._id]
            if (
                record.state is not ToolExecutionState.ATTEMPTED
                or self._admitted is None
                or record.tool_name is None
            ):
                raise _internal()
            mutating = record.tool_name is AgentToolName.INITIATE_TRANSFER
            if mutating:
                if type(operation) is not TrustedTransferOperation:
                    raise _internal()
                operation.verify_dispatched(
                    context=self._context, arguments=self._admitted.validated_call.arguments,
                )
            elif operation is not None:
                raise _internal()
            self._operation = operation
            self._ledger._records[self._id] = replace(
                record, state=ToolExecutionState.DISPATCHED, dispatched=True,
                operation_id=operation.operation_id if mutating else None,
                requires_reconciliation=mutating,
            )

    def complete(self, *, result: object, operation=None) -> tuple[ToolSuccess | ToolFailure, UUID]:
        from app.agents.tools.tool_result_validation import validate_tool_result

        # Revalidate even if the caller already checked schema. No external
        # status flag or arbitrary "success" assertion can create evidence.
        with self._ledger._lock:
            record = self._ledger._records[self._id]
            if record.state is not ToolExecutionState.DISPATCHED or self._admitted is None:
                raise _internal()
            if record.requires_reconciliation:
                if operation is not self._operation or operation is None or operation.operation_id != record.operation_id:
                    raise _internal()
            elif operation is not None:
                raise _internal()
            safe = validate_tool_result(
                admitted_call=self._admitted, result=result, mutation_operation=operation,
            )
            if isinstance(safe, ToolFailure):
                state = (ToolExecutionState.UNCERTAIN if record.requires_reconciliation
                         else ToolExecutionState.FAILED)
            else:
                state = ToolExecutionState.SUCCEEDED
            self._ledger._records[self._id] = replace(
                record, state=state, result=deepcopy(safe),
            )
            return safe, self._id

    def finish(self, error: BaseException | None) -> None:
        """Finalize unfinished attempts even for cancellation/BaseException."""
        with self._ledger._lock:
            record = self._ledger._records[self._id]
            if record.state is ToolExecutionState.ATTEMPTED:
                state = ToolExecutionState.BLOCKED
            elif record.state is ToolExecutionState.DISPATCHED:
                state = (ToolExecutionState.UNCERTAIN if record.requires_reconciliation
                        else ToolExecutionState.FAILED)
            else:
                # A later consumer failure is not a different service outcome.
                return
            self._ledger._records[self._id] = replace(
                record, state=state, error_code=_safe_error(error),
            )
