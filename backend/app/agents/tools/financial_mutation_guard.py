"""Trusted, request-scoped transfer intent binding and mutation protection.

Only trusted backend composition may construct this object, from an
authenticated customer's independently verified operation record and intent.
Never construct it from an LLM proposal or an unverified request body.
Durable operation identity/recovery is deliberately deferred to Step 9.11.
"""
from dataclasses import dataclass, field
from decimal import Decimal
from threading import Lock
from uuid import UUID, uuid5

from app.schemas.agent_context import AgentExecutionContext
from app.schemas.agent_error import AgentErrorCode, AgentException
from app.schemas.agent_tool import InitiateTransferArguments


# Stable application namespace. Changing it would change existing keys.
_TRANSFER_NAMESPACE = UUID("99f1dc82-b4b1-49e7-9dfd-82ab169a70a5")


def _valid_uuid(value: object) -> bool:
    return type(value) is UUID and value.int != 0


def _binding(context: AgentExecutionContext) -> tuple[UUID, UUID, UUID]:
    if type(context) is not AgentExecutionContext:
        raise AgentException(AgentErrorCode.ACCESS_DENIED)
    values = (context.user_id, context.request_id, context.conversation_id)
    if not all(_valid_uuid(value) for value in values):
        raise AgentException(AgentErrorCode.ACCESS_DENIED)
    return values


def _intent(arguments: InitiateTransferArguments) -> tuple[UUID, UUID, Decimal, str | None]:
    """Validate typed fields and detach the immutable intent from the model."""
    try:
        if (
            type(arguments) is not InitiateTransferArguments
            or set(vars(arguments)) != {
                "source_account_id", "beneficiary_id", "amount", "description",
            }
            or arguments.model_extra
        ):
            raise ValueError
        source = arguments.source_account_id
        beneficiary = arguments.beneficiary_id
        amount = arguments.amount
        description = arguments.description
        if (
            not _valid_uuid(source)
            or not _valid_uuid(beneficiary)
            or type(amount) is not Decimal
            or not amount.is_finite()
            or not Decimal("0") < amount <= Decimal("9999999999999999.99")
            or amount.as_tuple().exponent < -2
            or (
                description is not None and (
                    type(description) is not str
                    or not 1 <= len(description) <= 255
                    or description != description.strip()
                    or not description.isprintable()
                )
            )
        ):
            raise ValueError
        return (source, beneficiary, amount, description)
    except Exception:
        raise AgentException(AgentErrorCode.ACCESS_DENIED) from None


@dataclass(frozen=True, slots=True, init=False)
class TrustedTransferOperation:
    """One independently authorized operation, with one dispatch per binding.

    The operation ID must come from trusted backend state, not a tool call.
    A stable UUID key is derived from user + operation ID, never the amount
    or other financial details. Rebuilding the trusted binding for the same
    operation yields the same key; the existing transfer service validates
    idempotent payloads against persisted transactions.

    This request-local object is not durable proof of authentication,
    confirmation, approval, completion or rollback.
    """

    operation_id: UUID = field(repr=False)
    idempotency_key: UUID = field(repr=False)
    _context: AgentExecutionContext = field(repr=False, compare=False)
    _context_binding: tuple[UUID, UUID, UUID] = field(repr=False)
    _authorized_intent: tuple[UUID, UUID, Decimal, str | None] = field(repr=False)
    _lock: object = field(repr=False, compare=False)
    _started: bool = field(repr=False, compare=False)

    def __init__(
        self,
        *,
        context: AgentExecutionContext,
        operation_id: UUID,
        arguments: InitiateTransferArguments,
    ) -> None:
        binding = _binding(context)
        if not _valid_uuid(operation_id):
            raise AgentException(AgentErrorCode.ACCESS_DENIED)
        intent = _intent(arguments)
        object.__setattr__(self, "operation_id", operation_id)
        object.__setattr__(
            self, "idempotency_key",
            uuid5(_TRANSFER_NAMESPACE, f"{binding[0]}:{operation_id}"),
        )
        object.__setattr__(self, "_context", context)
        object.__setattr__(self, "_context_binding", binding)
        object.__setattr__(self, "_authorized_intent", intent)
        object.__setattr__(self, "_lock", Lock())
        object.__setattr__(self, "_started", False)

    @property
    def requires_reconciliation(self) -> bool:
        """Dispatch began; its outcome is not yet independently verified.

        Even a typed success remains provisional until later result/evidence
        stages. There is intentionally no reset or retry method.
        """
        with self._lock:
            return self._started

    def _check(
        self, context: AgentExecutionContext, arguments: InitiateTransferArguments,
    ) -> None:
        if (
            context is not self._context
            or _binding(context) != self._context_binding
            or _intent(arguments) != self._authorized_intent
            or self._started
        ):
            raise AgentException(AgentErrorCode.ACCESS_DENIED)

    def validate(
        self, *, context: AgentExecutionContext, arguments: InitiateTransferArguments,
    ) -> None:
        """Check without spending the one-shot dispatch reservation."""
        with self._lock:
            self._check(context, arguments)

    def begin_dispatch(
        self, *, context: AgentExecutionContext, arguments: InitiateTransferArguments,
    ) -> UUID:
        """Atomically bind and consume the reservation before service invocation."""
        with self._lock:
            self._check(context, arguments)
            object.__setattr__(self, "_started", True)
            return self.idempotency_key

    def verify_dispatched(
        self, *, context: AgentExecutionContext, arguments: InitiateTransferArguments,
    ) -> None:
        """Verify binding after dispatch without resetting or consuming it again."""
        with self._lock:
            if (
                context is not self._context
                or _binding(context) != self._context_binding
                or _intent(arguments) != self._authorized_intent
                or not self._started
            ):
                raise AgentException(AgentErrorCode.ACCESS_DENIED)
