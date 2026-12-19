"""Fail-closed verification of trusted handler results before evidence creation.

Do not accept JSON, dictionaries, arbitrary subclasses, or model-generated
results. Rebuild from exact typed, allowlisted fields; never serialize an
unverified result or use model_dump() to discard unknown fields.
"""
from decimal import Decimal
from uuid import UUID

from app.agents.tools.audited_tool_validation import AuditedToolCall
from app.agents.tools.financial_mutation_guard import TrustedTransferOperation
from app.agents.tools.tool_call_validation import ValidatedToolCall
from app.agents.tools.tool_registry import ToolDefinition, get_tool_definition
from app.models import AccountType, AccountStatus, TransactionStatus
from app.schemas.agent_context import AgentExecutionContext
from app.schemas.agent_error import AgentErrorCode, AgentException
from app.schemas.agent_tool import AgentToolName
from app.schemas.agent_tool_result import (
    AccountSummary, BeneficiarySummary, TransactionSummary,
    GetAccountsResult, GetAccountBalanceResult, GetBeneficiariesResult,
    GetTransactionHistoryResult, GetTransactionStatusResult, InitiateTransferResult,
    AccountsSuccess, BalanceSuccess, BeneficiariesSuccess, HistorySuccess,
    TransactionStatusSuccess, InitiateTransferSuccess, ToolSuccess, ToolFailure,
    ToolErrorCode,
)


_HEADER = {"request_id": UUID, "status": str, "tool_name": AgentToolName}
# Exact permitted model graph and leaf types. Tuples of one type denote
# bounded homogeneous collections, not arbitrary Python containers.
_MODEL_FIELDS = {
    AccountSummary: {
        "account_id": UUID, "masked_account_number": str, "account_type": AccountType,
        "status": AccountStatus, "balance": Decimal, "currency": str,
    },
    BeneficiarySummary: {
        "beneficiary_id": UUID, "masked_account_number": str, "is_active": bool,
    },
    TransactionSummary: {
        "transaction_id": UUID, "amount": Decimal, "currency": str, "status": TransactionStatus,
    },
    GetAccountsResult: {"accounts": (AccountSummary,)},
    GetAccountBalanceResult: {"account": AccountSummary},
    GetBeneficiariesResult: {"beneficiaries": (BeneficiarySummary,)},
    GetTransactionHistoryResult: {
        "transactions": (TransactionSummary,), "total": int, "limit": int, "offset": int,
    },
    GetTransactionStatusResult: {"transaction": TransactionSummary},
    InitiateTransferResult: {"transaction": TransactionSummary},
    AccountsSuccess: {**_HEADER, "data": GetAccountsResult},
    BalanceSuccess: {**_HEADER, "data": GetAccountBalanceResult},
    BeneficiariesSuccess: {**_HEADER, "data": GetBeneficiariesResult},
    HistorySuccess: {**_HEADER, "data": GetTransactionHistoryResult},
    TransactionStatusSuccess: {**_HEADER, "data": GetTransactionStatusResult},
    InitiateTransferSuccess: {**_HEADER, "data": InitiateTransferResult},
    ToolFailure: {**_HEADER, "error_code": ToolErrorCode},
}


def _invalid() -> AgentException:
    return AgentException(AgentErrorCode.INTERNAL_ERROR)


def _rebuild(value: object, expected: object):
    if type(expected) is tuple:
        if type(value) is not tuple or len(value) > 100:
            raise _invalid()
        return tuple(_rebuild(item, expected[0]) for item in value)

    if type(value) is not expected:
        raise _invalid()

    if expected in _MODEL_FIELDS:
        spec = _MODEL_FIELDS[expected]
        # Catch model_construct/model_copy bypasses, including excluded or
        # hidden extra data that normal serialization might silently discard.
        if (
            set(vars(value)) != set(spec)
            or set(expected.model_fields) != set(spec)
            or value.model_extra is not None
            or getattr(value, "__pydantic_private__", None) is not None
        ):
            raise _invalid()
        fields = {name: _rebuild(vars(value)[name], kind) for name, kind in spec.items()}
        return expected.model_validate(fields, strict=True)

    if expected is UUID and value.int == 0:
        raise _invalid()
    if expected is Decimal and not value.is_finite():
        raise _invalid()
    return value


def validate_tool_result(
    *,
    admitted_call: AuditedToolCall,
    result: object,
    mutation_operation: TrustedTransferOperation | None = None,
) -> ToolSuccess | ToolFailure:
    """Return a detached, strictly revalidated result, or a safe error.

    Only call from the active audited dispatcher. This is not authorization,
    a fresh database lookup, proof of ownership, or execution evidence.
    A mutation failure does not prove rollback; its operation remains
    consumed even if this verifier rejects the result.
    """
    try:
        if type(admitted_call) is not AuditedToolCall:
            raise _invalid()
        context = admitted_call.context
        validated = admitted_call.validated_call
        definition = admitted_call.definition
        if (
            type(context) is not AgentExecutionContext
            or any(type(v) is not UUID or v.int == 0 for v in (
                context.user_id, context.request_id, context.conversation_id,
            ))
            or type(validated) is not ValidatedToolCall
            or type(validated.tool_name) is not AgentToolName
            or type(definition) is not ToolDefinition
            or definition is not get_tool_definition(validated.tool_name)
            or type(validated.arguments) is not definition.argument_model
        ):
            raise _invalid()

        name = validated.tool_name
        args = validated.arguments
        if name is AgentToolName.INITIATE_TRANSFER:
            if type(mutation_operation) is not TrustedTransferOperation:
                raise _invalid()
            mutation_operation.verify_dispatched(context=context, arguments=args)
        elif mutation_operation is not None:
            raise _invalid()

        concrete = type(result)
        if concrete not in (definition.success_model, ToolFailure):
            raise _invalid()
        safe = _rebuild(result, concrete)
        if safe.tool_name is not name or safe.request_id != context.request_id:
            raise _invalid()
        if concrete is ToolFailure:
            if safe.status != "FAILURE":
                raise _invalid()
            return safe

        if safe.status != "SUCCESS":
            raise _invalid()
        # Bind successful read results to the specific requested identifier
        # or page. Transfer handler already checks source and beneficiary
        # against the service response; its public summary exposes amount.
        if name is AgentToolName.GET_ACCOUNT_BALANCE:
            if safe.data.account.account_id != args.account_id:
                raise _invalid()
        elif name is AgentToolName.GET_TRANSACTION_STATUS:
            if safe.data.transaction.transaction_id != args.transaction_id:
                raise _invalid()
        elif name is AgentToolName.GET_TRANSACTION_HISTORY:
            if safe.data.limit != args.limit or safe.data.offset != args.offset:
                raise _invalid()
        elif name is AgentToolName.INITIATE_TRANSFER:
            if safe.data.transaction.amount != args.amount:
                raise _invalid()
        return safe
    except Exception:
        # Do not forward validation details, raw results or financial data.
        raise _invalid() from None
