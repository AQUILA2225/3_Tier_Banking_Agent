from dataclasses import replace
from decimal import Decimal
from types import MappingProxyType
from unittest.mock import Mock
from uuid import UUID, uuid4

import pytest
from sqlalchemy.orm import Session

import app.agents.tools.banking_service_dispatch as dispatch
import app.agents.tools.tool_registry as registry
from app.agents.tools.audited_tool_validation import AuditedToolCall, AuditedToolValidator
from app.agents.tools.financial_mutation_guard import TrustedTransferOperation
from app.agents.tools.tool_authorization import ToolAuthorization
from app.agents.tools.tool_call_validation import ValidatedToolCall
from app.agents.tools.tool_result_validation import validate_tool_result
from app.models import AccountType, AccountStatus, TransactionStatus, User, UserRole
from app.schemas.agent_context import AgentExecutionContext
from app.schemas.agent_error import AgentErrorCode, AgentException
from app.schemas.agent_tool import (
    AgentToolName, GetAccountsArguments, GetAccountBalanceArguments,
    GetBeneficiariesArguments, GetTransactionHistoryArguments,
    GetTransactionStatusArguments, InitiateTransferArguments,
)
from app.schemas.agent_tool_result import (
    AccountSummary, BeneficiarySummary, TransactionSummary,
    GetAccountsResult, GetAccountBalanceResult, GetBeneficiariesResult,
    GetTransactionHistoryResult, GetTransactionStatusResult, InitiateTransferResult,
    AccountsSuccess, BalanceSuccess, BeneficiariesSuccess, HistorySuccess,
    TransactionStatusSuccess, InitiateTransferSuccess, ToolFailure, ToolErrorCode,
)
from app.services.guardrail_audit_service import GuardrailAuditService
from app.services.guardrail_service import GuardrailService

pytestmark = pytest.mark.unit


def account():
    return AccountSummary(
        account_id=uuid4(), masked_account_number="****1234", account_type=AccountType.SAVINGS,
        status=AccountStatus.ACTIVE, balance=Decimal("100.25"), currency="INR",
    )


def transaction():
    return TransactionSummary(
        transaction_id=uuid4(), amount=Decimal("500.25"), currency="INR",
        status=TransactionStatus.PENDING,
    )


def setup(name):
    context = AgentExecutionContext(uuid4(), uuid4(), uuid4())
    a, t = account(), transaction()
    if name is AgentToolName.GET_ACCOUNTS:
        args, data = GetAccountsArguments(), GetAccountsResult(accounts=(a,))
    elif name is AgentToolName.GET_ACCOUNT_BALANCE:
        args = GetAccountBalanceArguments(account_id=str(a.account_id))
        data = GetAccountBalanceResult(account=a)
    elif name is AgentToolName.GET_BENEFICIARIES:
        args = GetBeneficiariesArguments()
        data = GetBeneficiariesResult(beneficiaries=(
            BeneficiarySummary(beneficiary_id=uuid4(), masked_account_number="****1234", is_active=True),
        ))
    elif name is AgentToolName.GET_TRANSACTION_HISTORY:
        args = GetTransactionHistoryArguments(limit=10, offset=2)
        data = GetTransactionHistoryResult(transactions=(t,), total=3, limit=10, offset=2)
    elif name is AgentToolName.GET_TRANSACTION_STATUS:
        args = GetTransactionStatusArguments(transaction_id=str(t.transaction_id))
        data = GetTransactionStatusResult(transaction=t)
    else:
        args = InitiateTransferArguments(
            source_account_id=str(uuid4()), beneficiary_id=str(uuid4()),
            amount="500.25", description="Rent payment",
        )
        data = InitiateTransferResult(transaction=t)

    definition = registry.get_tool_definition(name)
    admitted = AuditedToolCall(
        context=context, validated_call=ValidatedToolCall(
            tool_name=name, arguments=args, completed_calls=0,
        ), definition=definition,
    )
    result = definition.success_model(request_id=context.request_id, tool_name=name, data=data)
    operation = None
    if name is AgentToolName.INITIATE_TRANSFER:
        operation = TrustedTransferOperation(context=context, operation_id=uuid4(), arguments=args)
        operation.begin_dispatch(context=context, arguments=args)
    return admitted, result, operation


def verify(admitted, result, operation=None):
    return validate_tool_result(admitted_call=admitted, result=result, mutation_operation=operation)


def denied(admitted, result, operation=None):
    with pytest.raises(AgentException) as exc:
        verify(admitted, result, operation)
    assert exc.value.code == AgentErrorCode.INTERNAL_ERROR.value
    return exc.value


@pytest.mark.parametrize("name", list(AgentToolName))
def test_all_success_results_rebuilt(name):
    admitted, result, operation = setup(name)
    safe = verify(admitted, result, operation)
    assert type(safe) is type(result)
    assert safe == result
    assert safe is not result and safe.data is not result.data
    assert safe.tool_name is name
    if name is AgentToolName.GET_ACCOUNTS:
        assert safe.data.accounts[0] is not result.data.accounts[0]
        assert type(safe.data.accounts[0].balance) is Decimal
    if operation:
        assert operation.requires_reconciliation
        assert str(operation.idempotency_key) not in safe.model_dump_json()


@pytest.mark.parametrize("name", list(AgentToolName))
@pytest.mark.parametrize("code", list(ToolErrorCode))
def test_all_typed_failures_preserved(name, code):
    admitted, _, operation = setup(name)
    failure = ToolFailure(request_id=admitted.context.request_id, tool_name=name, error_code=code)
    assert verify(admitted, failure, operation) == failure
    if operation:
        assert operation.requires_reconciliation


@pytest.mark.parametrize("change", [
    {"request_id": uuid4()}, {"request_id": UUID(int=0)}, {"request_id": "invalid"},
    {"tool_name": AgentToolName.GET_ACCOUNT_BALANCE}, {"tool_name": "get_accounts"},
    {"status": "FAILURE"}, {"raw_output": "PRIVATE_SECRET"},
    {"data": {"accounts": ()}},
])
def test_forged_header_and_extra_fields(change):
    admitted, result, _ = setup(AgentToolName.GET_ACCOUNTS)
    error = denied(admitted, result.model_copy(update=change))
    assert "PRIVATE_SECRET" not in str(error)


@pytest.mark.parametrize("change", [
    {"balance": 100.25}, {"balance": True}, {"balance": Decimal("NaN")},
    {"balance": Decimal("-1")}, {"balance": Decimal("1.001")},
    {"currency": "USD"}, {"masked_account_number": "123456789012"},
    {"account_id": UUID(int=0)}, {"status": "ACTIVE"}, {"account_number": "PRIVATE_NUMBER"},
])
def test_forged_nested_account(change):
    admitted, result, _ = setup(AgentToolName.GET_ACCOUNTS)
    item = result.data.accounts[0].model_copy(update=change)
    data = result.data.model_copy(update={"accounts": (item,)})
    error = denied(admitted, result.model_copy(update={"data": data}))
    assert "PRIVATE_NUMBER" not in str(error)


@pytest.mark.parametrize("kind", ["duplicate", "oversized", "list", "dict", "subclass", "missing"])
def test_invalid_collection(kind):
    admitted, result, _ = setup(AgentToolName.GET_ACCOUNTS)
    item = result.data.accounts[0]
    class AccountSubclass(AccountSummary):
        pass
    values = {
        "duplicate": (item, item),
        "oversized": tuple(account() for _ in range(101)),
        "list": [item],
        "dict": (item.model_dump(),),
        "subclass": (AccountSubclass.model_validate(item.model_dump()),),
        "missing": (AccountSummary.model_construct(account_id=uuid4()),),
    }
    data = result.data.model_copy(update={"accounts": values[kind]})
    denied(admitted, result.model_copy(update={"data": data}))


@pytest.mark.parametrize("value", ["true", 1, "PRIVATE_BOOL"])
def test_invalid_beneficiary_flag(value):
    admitted, result, _ = setup(AgentToolName.GET_BENEFICIARIES)
    item = result.data.beneficiaries[0].model_copy(update={"is_active": value})
    denied(admitted, result.model_copy(update={
        "data": result.data.model_copy(update={"beneficiaries": (item,)}),
    }))


@pytest.mark.parametrize("field,value", [
    ("limit", 20), ("offset", 1), ("total", 4), ("total", True),
    ("transactions", ()), ("offset", -1),
])
def test_invalid_history_page(field, value):
    admitted, result, _ = setup(AgentToolName.GET_TRANSACTION_HISTORY)
    denied(admitted, result.model_copy(update={"data": result.data.model_copy(update={field: value})}))


def test_balance_account_binding():
    admitted, result, _ = setup(AgentToolName.GET_ACCOUNT_BALANCE)
    denied(admitted, result.model_copy(update={"data": GetAccountBalanceResult(account=account())}))


def test_transaction_id_binding():
    admitted, result, _ = setup(AgentToolName.GET_TRANSACTION_STATUS)
    denied(admitted, result.model_copy(update={"data": GetTransactionStatusResult(transaction=transaction())}))


@pytest.mark.parametrize("status", list(TransactionStatus))
def test_transfer_actual_status_preserved(status):
    admitted, result, operation = setup(AgentToolName.INITIATE_TRANSFER)
    txn = result.data.transaction.model_copy(update={"status": status})
    data = result.data.model_copy(update={"transaction": txn})
    assert verify(admitted, result.model_copy(update={"data": data}), operation).data.transaction.status is status


def test_transfer_amount_binding_preserves_reconciliation():
    admitted, result, operation = setup(AgentToolName.INITIATE_TRANSFER)
    txn = result.data.transaction.model_copy(update={"amount": Decimal("1.25")})
    denied(admitted, result.model_copy(update={
        "data": result.data.model_copy(update={"transaction": txn}),
    }), operation)
    assert operation.requires_reconciliation


@pytest.mark.parametrize("kind", ["missing", "unconsumed", "foreign", "changed_intent"])
def test_transfer_operation_required(kind):
    admitted, result, operation = setup(AgentToolName.INITIATE_TRANSFER)
    args = admitted.validated_call.arguments
    if kind == "missing":
        bad = None
    else:
        context = replace(admitted.context) if kind == "foreign" else admitted.context
        if kind == "changed_intent":
            args = args.model_copy(update={"amount": Decimal("1.25")})
        bad = TrustedTransferOperation(context=context, operation_id=uuid4(), arguments=args)
        if kind != "unconsumed":
            bad.begin_dispatch(context=context, arguments=args)
    denied(admitted, result, bad)
    assert operation.requires_reconciliation


@pytest.mark.parametrize("change", [
    {"error_code": "NOT_FOUND"}, {"error_code": "PRIVATE_EXCEPTION"},
    {"status": "SUCCESS"}, {"message": "PRIVATE_EXCEPTION"},
    {"request_id": uuid4()}, {"tool_name": AgentToolName.GET_BENEFICIARIES},
])
def test_forged_failure(change):
    admitted, _, _ = setup(AgentToolName.GET_ACCOUNTS)
    result = ToolFailure(request_id=admitted.context.request_id,
                         tool_name=AgentToolName.GET_ACCOUNTS, error_code=ToolErrorCode.NOT_FOUND)
    denied(admitted, result.model_copy(update=change))


def test_wrong_concrete_class():
    admitted, _, _ = setup(AgentToolName.GET_ACCOUNTS)
    _, result, _ = setup(AgentToolName.GET_ACCOUNT_BALANCE)
    denied(admitted, result)


@pytest.mark.parametrize("value", [None, {}, "raw result", True])
def test_untyped_result(value):
    admitted, _, _ = setup(AgentToolName.GET_ACCOUNTS)
    denied(admitted, value)


def test_mismatched_registry_definition():
    admitted, result, _ = setup(AgentToolName.GET_ACCOUNTS)
    denied(replace(admitted, definition=registry.get_tool_definition(AgentToolName.GET_BENEFICIARIES)), result)


def test_read_with_mutation_binding_denied():
    admitted, result, _ = setup(AgentToolName.GET_ACCOUNTS)
    _, _, operation = setup(AgentToolName.INITIATE_TRANSFER)
    denied(admitted, result, operation)


def test_dispatcher_rejects_forged_result_before_release(monkeypatch):
    user = User(id=uuid4(), full_name="Test Customer", email="result@example.com",
                password_hash="test-only-hash", role=UserRole.CUSTOMER.value, is_active=True)
    auth = ToolAuthorization(authenticated_user=user, request_id=str(uuid4()),
                             conversation_id=uuid4(), conversation_owner_id=user.id)
    persist = Mock(side_effect=lambda record: record.event_id)
    monkeypatch.setattr(GuardrailAuditService, "record_independent", persist)
    validator = AuditedToolValidator(
        authorization=auth, check_deadline=lambda: None, guardrails=GuardrailService(),
    )
    name = AgentToolName.GET_ACCOUNTS
    forged = AccountsSuccess(request_id=uuid4(), tool_name=name, data=GetAccountsResult(accounts=()))
    handler = Mock(return_value=forged)
    entries = dict(registry._BANKING_TOOL_REGISTRY)
    entries[name] = replace(entries[name], handler=handler)
    monkeypatch.setattr(registry, "_BANKING_TOOL_REGISTRY", MappingProxyType(entries))

    class TrackingSession(Session):
        closed = False
        def close(self):
            super().close()
            self.closed = True

    db = TrackingSession()
    monkeypatch.setattr(dispatch, "SessionLocal", lambda: db)
    dispatcher = dispatch.BankingServiceDispatcher(validator=validator)
    with pytest.raises(AgentException) as exc:
        with dispatcher.dispatch(context=auth.context, tool_name=name.value, arguments_json="{}"):
            pytest.fail("Forged result escaped the dispatcher")
    assert exc.value.code == AgentErrorCode.INTERNAL_ERROR.value
    assert db.closed
    assert not validator.snapshot().active
    handler.assert_called_once()
    persist.assert_called_once()
