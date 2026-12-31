"""Single backend-only entry point for secure banking tool execution.

Construct exactly one instance per authenticated agent request, from trusted
authorization and the request's existing deadline callback. The orchestrator
provides an independently authorized transfer intent/operation ID only when
available. Never construct the executor or its operation binding from a model
proposal. Do not expose this class as a LangChain tool or serialize evidence.
"""
import asyncio
from collections.abc import Callable
from contextvars import ContextVar, copy_context
from threading import Event, Lock
from dataclasses import dataclass, field
from uuid import UUID

from app.agents.tools.audited_tool_validation import AuditedToolValidator
from app.agents.tools.banking_service_dispatch import BankingServiceDispatcher, DispatchedToolCall
from app.agents.tools.financial_mutation_guard import TrustedTransferOperation
from app.agents.tools.tool_authorization import ToolAuthorization
from app.agents.tools.tool_execution_budget import ( ToolBudgetSnapshot, ToolExecutionBudget,)
from app.agents.tools.tool_execution_evidence import ( ToolEvidenceSnapshot, ToolExecutionState, ToolExecutionEvidence, )
from app.schemas.agent_context import AgentExecutionContext
from app.schemas.agent_error import AgentErrorCode, AgentException
from app.schemas.agent_tool import AgentToolName, InitiateTransferArguments
from app.schemas.agent_tool_result import ToolSuccess, ToolFailure
from app.services.guardrail_service import GuardrailService


def _internal() -> AgentException:
    return AgentException(AgentErrorCode.INTERNAL_ERROR)


def _safe_error(error: AgentException) -> AgentException:
    # Reconstruct from the existing fixed-message catalog; never forward
    # a mutated exception's message, details or provider/database text.
    try:
        return AgentException(AgentErrorCode(error.code))
    except Exception:
        return _internal()


@dataclass(frozen=True, slots=True)
class ExecutedToolCall:
    """Backend-only validated result and its evidence reference.

    SUCCEEDED means a verified handler result, not necessarily that a
    transaction completed. A financial failure can be UNCERTAIN.
    """
    evidence_id: UUID
    state: ToolExecutionState
    result: ToolSuccess | ToolFailure = field(repr=False)
    requires_reconciliation: bool = False


class SecureToolExecutor:
    """Compose and retain a single authorization, budget, audit and ledger.

    execute() takes only the untrusted proposal. It accepts no identity,
    services, registry, call count, idempotency key or result from the model.
    The synchronous and asynchronous entry points share a submission gate.
    Async cancellation is cooperative: retain ownership until the actual
    worker finishes and its session closes. Never retry a banking call.
    """
    __slots__ = (
        "_authorization", "_validator", "_dispatcher", "_operation",
        "_entry_lock", "_entry_active", "_cancel_signal",
    )

    def __init__(
        self,
        *,
        authorization: ToolAuthorization,
        check_deadline: Callable[[], None],
        guardrails: GuardrailService | None = None,
        trusted_operation_id: UUID | None = None,
        trusted_transfer_arguments: InitiateTransferArguments | None = None,
    ) -> None:
        try:
            if type(authorization) is not ToolAuthorization:
                raise AgentException(AgentErrorCode.ACCESS_DENIED)
            authorization.validate_context(authorization.context)

            if (trusted_operation_id is None) != (trusted_transfer_arguments is None):
                raise AgentException(AgentErrorCode.ACCESS_DENIED)
            operation = None
            if trusted_operation_id is not None:
                operation = TrustedTransferOperation(
                    context=authorization.context,
                    operation_id=trusted_operation_id,
                    arguments=trusted_transfer_arguments,
                )

            if not callable(check_deadline):
                raise _internal()
            cancel_signal: ContextVar[Event | None] = ContextVar(
                "banking_tool_cancel_signal", default=None,
            )

            def checkpoint() -> None:
                # Only the worker's own cancellation signal is consulted.
                signal = cancel_signal.get()
                if signal is not None and signal.is_set():
                    raise AgentException(AgentErrorCode.TIMEOUT)
                if check_deadline() is not None:
                    raise _internal()
                if signal is not None and signal.is_set():
                    raise AgentException(AgentErrorCode.TIMEOUT)

            # Reuse the same configured service for audited evaluation and
            # budget. No optional unaudited path or injectable handler.
            service = GuardrailService() if guardrails is None else guardrails
            validator = AuditedToolValidator(
                authorization=authorization, check_deadline=checkpoint,
                guardrails=service,
            )
            dispatcher = BankingServiceDispatcher(
                validator=validator, mutation_operation=operation,
            )
        except AgentException as error:
            raise _safe_error(error) from None
        except Exception:
            raise _internal() from None

        self._authorization = authorization
        self._operation = operation
        self._validator = validator
        self._dispatcher = dispatcher
        self._entry_lock = Lock()
        self._entry_active = False
        self._cancel_signal = cancel_signal

    @property
    def context(self) -> AgentExecutionContext:
        """Trusted request context for backend orchestration only."""
        self._authorization.validate_context(self._authorization.context)
        return self._authorization.context
    
    @property
    def execution_budget(self) -> ToolExecutionBudget:
        """Canonical budget retained by this executor."""
        self._authorization.validate_context(self._authorization.context)
        return self._validator.execution_budget

    @property
    def execution_evidence(self) -> ToolExecutionEvidence:
        """Canonical evidence ledger retained by this executor."""
        self._authorization.validate_context(self._authorization.context)
        return self._validator.execution_evidence

    def owns_execution_resources(
        self,
        *,
        authorization: ToolAuthorization,
        tool_budget: ToolExecutionBudget,
        evidence: ToolExecutionEvidence,
    ) -> bool:
        """Verify that state uses this executor's exact request resources."""
        self._authorization.validate_context(self._authorization.context)

        return (
            type(authorization) is ToolAuthorization
            and type(tool_budget) is ToolExecutionBudget
            and type(evidence) is ToolExecutionEvidence
            and self._authorization is authorization
            and self._validator.execution_budget is tool_budget
            and self._validator.execution_evidence is evidence
        )

    @property
    def requires_reconciliation(self) -> bool:
        """Conservative flag also available when execute raises an error."""
        self._authorization.validate_context(self._authorization.context)
        return self._operation is not None and self._operation.requires_reconciliation

    @property
    def reconciliation_operation_id(self) -> UUID | None:
        """Recovery correlation only; never expose to the model."""
        return self._operation.operation_id if self.requires_reconciliation else None

    def budget_snapshot(self) -> ToolBudgetSnapshot:
        self._authorization.validate_context(self._authorization.context)
        return self._validator.snapshot()

    def evidence_snapshot(self) -> ToolEvidenceSnapshot:
        return self._validator.evidence_snapshot(context=self.context)

    @property
    def execution_pending(self) -> bool:
        """Includes queued workers and cancellation cleanup, not just DB work."""
        with self._entry_lock:
            return self._entry_active

    def _claim(self) -> bool:
        with self._entry_lock:
            if self._entry_active:
                return False
            self._entry_active = True
            return True

    def _release(self) -> None:
        with self._entry_lock:
            self._entry_active = False

    def _reject_busy(self, *, tool_name: object) -> ExecutedToolCall:
        """Preserve mandatory audit and evidence for an overlapping proposal."""
        context = self._authorization.context
        try:
            self._authorization.validate_context(context)
        except AgentException as error:
            self._validator._audit_denial(error, user_id=None, request_id=None)
            raise _safe_error(error) from None

        try:
            with self._validator._evidence.attempt(context=context, tool_name=tool_name):
                error = AgentException(AgentErrorCode.CONVERSATION_BUSY)
                self._validator._audit_denial(
                    error, user_id=context.user_id, request_id=context.request_id,
                )
                raise error
        except AgentException as error:
            raise _safe_error(error) from None
        except Exception:
            raise _internal() from None

    def execute(self, *, tool_name: object, arguments_json: object) -> ExecutedToolCall:
        """Execute synchronously under the request's single submission gate."""
        if not self._claim():
            return self._reject_busy(tool_name=tool_name)
        try:
            return self._execute(tool_name=tool_name, arguments_json=arguments_json)
        finally:
            self._release()

    async def execute_async(self, *, tool_name: object, arguments_json: object) -> ExecutedToolCall:
        """Offload the entire audited call; never abandon an in-flight worker.

        The trusted deadline is checked in the same worker as the banking
        session. Cancellation is cooperative, not a hard database interrupt.
        A queued worker sees cancellation at admission; running work drains.
        Do not wrap this in a timeout that discards the awaiting task.
        """
        claimed = self._claim()
        signal = Event()

        def run() -> ExecutedToolCall:
            token = self._cancel_signal.set(signal)
            try:
                if not claimed:
                    return self._reject_busy(tool_name=tool_name)
                return self._execute(tool_name=tool_name, arguments_json=arguments_json)
            finally:
                self._cancel_signal.reset(token)

        try:
            # Shield an executor Future (not a child asyncio Task). An outer
            # cancellation must not cancel the actual worker-completion signal.
            loop = asyncio.get_running_loop()
            worker = loop.run_in_executor(None, copy_context().run, run)
        except Exception:
            if claimed:
                self._release()
            raise _internal() from None

        try:
            try:
                return await asyncio.shield(worker)
            except asyncio.CancelledError:
                signal.set()
                # Repeated cancellation must not shorten the drain. Retrieve
                # any worker exception to avoid unobserved-future warnings.
                while not worker.done():
                    try:
                        await asyncio.shield(worker)
                    except asyncio.CancelledError:
                        continue
                    except BaseException:
                        break
                if worker.done() and not worker.cancelled():
                    worker.exception()
                raise
        finally:
            if claimed:
                self._release()

    def _execute(self, *, tool_name: object, arguments_json: object) -> ExecutedToolCall:
        """Dispatch through all mandatory security layers and release scope.

        Unknown names and malformed proposals are sent to the existing
        audited validator, not rejected by an unaudited shortcut.
        """
        try:
            with self._dispatcher.dispatch(
                context=self._authorization.context,
                tool_name=tool_name, arguments_json=arguments_json,
            ) as pending:
                if (
                    type(pending) is not DispatchedToolCall
                    or pending.admitted_call.context is not self.context
                    or type(pending.evidence_id) is not UUID
                    or pending.evidence_id.int == 0
                ):
                    raise _internal()

                # Release only a verified result backed by this request's
                # actual retained evidence, not by an arbitrary result flag.
                snapshot = self.evidence_snapshot()
                matches = tuple(
                    record for record in snapshot.records
                    if record.evidence_id == pending.evidence_id
                )
                if len(matches) != 1:
                    raise _internal()
                record = matches[0]
                name = pending.admitted_call.validated_call.tool_name
                if (
                    snapshot.request_id != self.context.request_id
                    or record.request_id != self.context.request_id
                    or record.user_id != self.context.user_id
                    or record.conversation_id != self.context.conversation_id
                    or record.tool_name is not name
                    or record.dispatched is not True
                    or record.result is None
                    or type(record.result) is not type(pending.result)
                    or record.result != pending.result
                ):
                    raise _internal()

                if name is AgentToolName.INITIATE_TRANSFER:
                    if (
                        self._operation is None
                        or pending.mutation_operation is not self._operation
                        or record.operation_id != self._operation.operation_id
                        or record.requires_reconciliation is not True
                        or not self._operation.requires_reconciliation
                    ):
                        raise _internal()
                elif (
                    pending.mutation_operation is not None
                    or record.operation_id is not None
                    or record.requires_reconciliation is not False
                ):
                    raise _internal()

                if type(record.result) is ToolFailure:
                    expected = (ToolExecutionState.UNCERTAIN if record.requires_reconciliation
                                else ToolExecutionState.FAILED)
                else:
                    expected = ToolExecutionState.SUCCEEDED
                if record.state is not expected:
                    raise _internal()

                self._validator.ensure_deadline()
                outcome = ExecutedToolCall(
                    evidence_id=record.evidence_id, state=record.state,
                    result=record.result, requires_reconciliation=record.requires_reconciliation,
                )
            # No open session or active scope belonging to this call remains.
            return outcome
        except AgentException as error:
            raise _safe_error(error) from None
        except Exception:
            raise _internal() from None
