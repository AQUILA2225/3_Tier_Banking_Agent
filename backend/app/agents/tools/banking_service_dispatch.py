"""Dispatch audited banking calls using a short-lived clean session.

Internal backend component only. Transfer initiation requires a one-shot
trusted operation binding. Results are strictly revalidated before release;
request-bound execution evidence is recorded before releasing the result.
"""
import logging
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from uuid import UUID

from sqlalchemy.orm import Session

from app.agents.tools.audited_tool_validation import (
    AuditedToolCall, AuditedToolValidator,
)
from app.agents.tools.financial_mutation_guard import TrustedTransferOperation
from app.agents.tools.tool_call_validation import ValidatedToolCall
from app.agents.tools.tool_registry import (
    ToolAccess, get_tool_definition,
)
from app.db.session import SessionLocal
from app.schemas.agent_context import AgentExecutionContext
from app.schemas.agent_error import AgentErrorCode, AgentException
from app.schemas.agent_tool import AgentToolName
from app.schemas.agent_tool_result import ToolSuccess, ToolFailure


logger = logging.getLogger(__name__)


_READ_TOOLS = frozenset({
    AgentToolName.GET_ACCOUNTS,
    AgentToolName.GET_ACCOUNT_BALANCE,
    AgentToolName.GET_BENEFICIARIES,
    AgentToolName.GET_TRANSACTION_HISTORY,
    AgentToolName.GET_TRANSACTION_STATUS,
})


@dataclass(frozen=True, slots=True)
class DispatchedToolCall:
    """Backend-only validated result and recorded evidence identifier."""

    admitted_call: AuditedToolCall = field(repr=False)
    result: ToolSuccess | ToolFailure = field(repr=False)
    mutation_operation: TrustedTransferOperation | None = field(default=None, repr=False)
    evidence_id: UUID | None = None


def _require_clean_session(db: object) -> None:
    if (
        not isinstance(db, Session)
        or db.is_active is not True
        or db.in_transaction() is not False
        or db.new
        or db.dirty
        or db.deleted
        or db.identity_map
    ):
        raise AgentException(AgentErrorCode.INTERNAL_ERROR)


class BankingServiceDispatcher:
    """One dispatcher around the request's existing audited validator.

    The synchronous context manager keeps the validator's attempt scope
    active while the backend handles the pending result. The banking session
    is closed before yielding. No session or service is exposed in the result.
    """

    __slots__ = ("_validator", "_mutation_operation")

    def __init__(
        self, *, validator: AuditedToolValidator,
        mutation_operation: TrustedTransferOperation | None = None,
    ) -> None:
        if type(validator) is not AuditedToolValidator:
            raise AgentException(AgentErrorCode.GUARDRAIL_UNAVAILABLE)
        if mutation_operation is not None and type(mutation_operation) is not TrustedTransferOperation:
            raise AgentException(AgentErrorCode.ACCESS_DENIED)
        self._validator = validator
        self._mutation_operation = mutation_operation

    @contextmanager
    def dispatch(
        self,
        *,
        context: AgentExecutionContext,
        tool_name: object,
        arguments_json: object,
    ) -> Iterator[DispatchedToolCall]:
        """Admit, audit, then dispatch exactly one registered handler.

        Accepts only the original proposal and trusted context. No caller
        supplied service, session, callable, prevalidated arguments or
        idempotency key is accepted. Do not externally expose this interface.
        """
        with self._validator._evidence.attempt(
            context=context, tool_name=tool_name,
        ) as evidence, self._validator.validate(
            context=context, tool_name=tool_name, arguments_json=arguments_json,
        ) as admitted:
            user_id, request_id = context.user_id, context.request_id
            handler_started = False
            operation = None
            try:
                if (
                    type(admitted) is not AuditedToolCall
                    or admitted.context is not context
                    or type(admitted.validated_call) is not ValidatedToolCall
                ):
                    raise AgentException(AgentErrorCode.GUARDRAIL_UNAVAILABLE)

                if evidence is None:
                    raise AgentException(AgentErrorCode.INTERNAL_ERROR)
                evidence.admit(admitted)

                validated = admitted.validated_call
                definition = admitted.definition
                if (
                    type(validated.tool_name) is not AgentToolName
                    or definition is not get_tool_definition(validated.tool_name)
                    or type(validated.arguments) is not definition.argument_model
                ):
                    raise AgentException(AgentErrorCode.GUARDRAIL_UNAVAILABLE)

                # Only the five reads and initiation-only mutation are
                # accepted. Never let arbitrary registry metadata enable writes.
                if validated.tool_name in _READ_TOOLS:
                    if definition.access is not ToolAccess.READ or definition.requires_idempotency_key:
                        raise AgentException(AgentErrorCode.ACCESS_DENIED)
                elif validated.tool_name is AgentToolName.INITIATE_TRANSFER:
                    if (
                        definition.access is not ToolAccess.WRITE
                        or not definition.requires_idempotency_key
                        or self._mutation_operation is None
                    ):
                        raise AgentException(AgentErrorCode.ACCESS_DENIED)
                    operation = self._mutation_operation
                    operation.validate(context=context, arguments=validated.arguments)
                else:
                    raise AgentException(AgentErrorCode.ACCESS_DENIED)

                self._validator.ensure_deadline()

                # Do not use SessionLocal.begin(): existing banking services
                # open, commit and roll back their own transactions.
                with SessionLocal() as db:
                    _require_clean_session(db)
                    service = definition.service_type(db)
                    # Constructors must not begin transactions or load data.
                    _require_clean_session(db)
                    self._validator.ensure_deadline()

                    if operation is None:
                        evidence.mark_dispatched()
                        handler_started = True
                        result = definition.handler(
                            context=context,
                            arguments=validated.arguments,
                            service=service,
                        )
                    else:
                        # Mark conservatively before invocation. Do not reset
                        # after failure, cleanup errors or downstream failures.
                        key = operation.begin_dispatch(
                            context=context, arguments=validated.arguments,
                        )
                        evidence.mark_dispatched(operation)
                        handler_started = True
                        result = definition.handler(
                            context=context,
                            arguments=validated.arguments,
                            service=service,
                            idempotency_key=key,
                        )

                    # Service transaction ownership must have completed.
                    # Closing the session rolls back any leftover transaction.
                    if db.in_transaction() is not False or db.is_active is not True:
                        raise AgentException(AgentErrorCode.INTERNAL_ERROR)


                # A late deadline cannot undo a committed mutation.
                # Preserve the operation's reconciliation requirement even
                # when this check prevents release of the provisional result.
                # Read calls also cannot release a stale response.
                self._validator.ensure_deadline()

                result, evidence_id = evidence.complete(result=result, operation=operation)

            except AgentException as error:
                if not handler_started:
                    self._validator._audit_denial(
                        error, user_id=user_id, request_id=request_id,
                    )
                raise
            except Exception:
                # Never expose database URLs, SQL, data or exception strings.
                logger.error("BANKING_TOOL_DISPATCH_FAILED")
                error = AgentException(AgentErrorCode.INTERNAL_ERROR)
                if not handler_started:
                    self._validator._audit_denial(
                        error, user_id=user_id, request_id=request_id,
                    )
                raise error from None

            # The banking session has closed; the audited attempt is still
            # active. Do not catch or relabel downstream result/evidence errors.
            yield DispatchedToolCall(
                admitted_call=admitted, result=result, mutation_operation=operation,
                evidence_id=evidence_id,
            )
