from dataclasses import replace, FrozenInstanceError
from decimal import Decimal
from types import MappingProxyType
from unittest.mock import Mock
from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

import app.agents.tools.banking_service_dispatch as dispatch
import app.agents.tools.tool_registry as registry
from app.agents.tools.secure_tool_executor import SecureToolExecutor, ExecutedToolCall
from app.agents.tools.tool_authorization import ToolAuthorization
from app.agents.tools.tool_execution_evidence import ToolExecutionState
from app.models import User, UserRole, AccountType, AccountStatus, TransactionStatus
from app.schemas.agent_error import AgentErrorCode, AgentException
from app.schemas.agent_tool import AgentToolName, InitiateTransferArguments
from app.schemas.agent_tool_result import (
    AccountsSuccess, BalanceSuccess, BeneficiariesSuccess, HistorySuccess,
    TransactionStatusSuccess, InitiateTransferSuccess, GetAccountsResult,
    GetAccountBalanceResult, GetBeneficiariesResult, GetTransactionHistoryResult,
    GetTransactionStatusResult, InitiateTransferResult, AccountSummary,
    TransactionSummary, ToolFailure, ToolErrorCode,
)
from app.services.guardrail_audit_service import GuardrailAuditError, GuardrailAuditService
from app.services.guardrail_service import GuardrailService

pytestmark = pytest.mark.unit
State = ToolExecutionState


@pytest.fixture
def infra(monkeypatch):
    user = User(id=uuid4(), full_name="Executor Customer", email="executor@example.com",
                password_hash="test-only-hash", role=UserRole.CUSTOMER.value, is_active=True)
    auth = ToolAuthorization(authenticated_user=user, request_id=str(uuid4()),
                             conversation_id=uuid4(), conversation_owner_id=user.id)
    persist = Mock(side_effect=lambda record: record.event_id)
    monkeypatch.setattr(GuardrailAuditService, "record_independent", persist)
    clock = Mock(return_value=None)
    sessions = []

    class TrackingSession(Session):
        closed = False

        def close(self):
            super().close()
            self.closed = True

    def new_session():
        db = TrackingSession()
        sessions.append(db)
        return db

    monkeypatch.setattr(dispatch, "SessionLocal", new_session)
    return auth, persist, clock, sessions


def executor(infra, **kwargs):
    return SecureToolExecutor(authorization=infra[0], check_deadline=infra[2], **kwargs)


def install(monkeypatch, name, handler):
    entries = dict(registry._BANKING_TOOL_REGISTRY)
    entries[name] = replace(entries[name], handler=handler)
    monkeypatch.setattr(registry, "_BANKING_TOOL_REGISTRY", MappingProxyType(entries))


def ok(context):
    return AccountsSuccess(request_id=context.request_id, tool_name=AgentToolName.GET_ACCOUNTS,
                           data=GetAccountsResult(accounts=()))


def transfer_args():
    return InitiateTransferArguments(
        source_account_id=str(uuid4()), beneficiary_id=str(uuid4()),
        amount="500.25", description="Rent payment",
    )


def txn(amount=Decimal("500.25")):
    return TransactionSummary(transaction_id=uuid4(), amount=amount,
                              currency="INR", status=TransactionStatus.PENDING)


def transfer_success(context, arguments):
    return InitiateTransferSuccess(
        request_id=context.request_id, tool_name=AgentToolName.INITIATE_TRANSFER,
        data=InitiateTransferResult(transaction=txn(arguments.amount)),
    )


def denied(exec_, code, name="get_accounts", payload="{}"):
    with pytest.raises(AgentException) as exc:
        exec_.execute(tool_name=name, arguments_json=payload)
    assert exc.value.code == code.value


@pytest.mark.parametrize("name", list(AgentToolName))
def test_all_six_tools_share_mandatory_execution_path(infra, monkeypatch, name):
    auth, persist, clock, sessions = infra
    args = transfer_args()
    op_id = uuid4()
    exec_ = executor(infra, **(
        {"trusted_operation_id": op_id, "trusted_transfer_arguments": args}
        if name is AgentToolName.INITIATE_TRANSFER else {}
    ))
    ctx = auth.context
    account = AccountSummary(
        account_id=uuid4(), masked_account_number="****1234", account_type=AccountType.SAVINGS,
        status=AccountStatus.ACTIVE, balance=Decimal("100.25"), currency="INR",
    )
    transaction = txn()

    if name is AgentToolName.GET_ACCOUNTS:
        data, payload = GetAccountsResult(accounts=(account,)), "{}"
    elif name is AgentToolName.GET_ACCOUNT_BALANCE:
        data = GetAccountBalanceResult(account=account)
        payload = '{"account_id":"' + str(account.account_id) + '"}'
    elif name is AgentToolName.GET_BENEFICIARIES:
        data, payload = GetBeneficiariesResult(beneficiaries=()), "{}"
    elif name is AgentToolName.GET_TRANSACTION_HISTORY:
        data = GetTransactionHistoryResult(transactions=(transaction,), total=1, limit=20, offset=0)
        payload = "{}"
    elif name is AgentToolName.GET_TRANSACTION_STATUS:
        data = GetTransactionStatusResult(transaction=transaction)
        payload = '{"transaction_id":"' + str(transaction.transaction_id) + '"}'
    else:
        data, payload = InitiateTransferResult(transaction=transaction), args.model_dump_json()
    expected = registry.get_tool_definition(name).success_model(
        request_id=ctx.request_id, tool_name=name, data=data,
    )

    def handler(**kwargs):
        assert kwargs["context"] is ctx
        assert persist.call_count == 1
        assert exec_.budget_snapshot().active
        assert exec_.evidence_snapshot().records[-1].state is State.DISPATCHED
        assert ("idempotency_key" in kwargs) == (name is AgentToolName.INITIATE_TRANSFER)
        return expected

    mock = Mock(side_effect=handler)
    install(monkeypatch, name, mock)
    outcome = exec_.execute(tool_name=name.value, arguments_json=payload)
    assert type(outcome) is ExecutedToolCall
    assert outcome.result == expected
    assert outcome.state is State.SUCCEEDED
    assert not exec_.budget_snapshot().active
    assert exec_.budget_snapshot().used_calls == 1
    record = exec_.evidence_snapshot().records[-1]
    assert outcome.evidence_id == record.evidence_id
    assert outcome.requires_reconciliation == (name is AgentToolName.INITIATE_TRANSFER)
    assert exec_.requires_reconciliation == outcome.requires_reconciliation
    assert exec_.reconciliation_operation_id == (op_id if outcome.requires_reconciliation else None)
    mock.assert_called_once()
    assert len(sessions) == 1 and sessions[0].closed


@pytest.mark.parametrize("bad_auth", [None, {}, Mock()])
def test_requires_trusted_authorization(infra, bad_auth):
    with pytest.raises(AgentException) as exc:
        SecureToolExecutor(authorization=bad_auth, check_deadline=infra[2])
    assert exc.value.code == AgentErrorCode.ACCESS_DENIED.value


@pytest.mark.parametrize("kind", ["id_only", "arguments_only", "bad_id", "bad_arguments"])
def test_trusted_transfer_binding_is_explicit(infra, kind):
    values = {
        "id_only": {"trusted_operation_id": uuid4()},
        "arguments_only": {"trusted_transfer_arguments": transfer_args()},
        "bad_id": {"trusted_operation_id": "invalid", "trusted_transfer_arguments": transfer_args()},
        "bad_arguments": {"trusted_operation_id": uuid4(), "trusted_transfer_arguments": {}},
    }
    with pytest.raises(AgentException) as exc:
        executor(infra, **values[kind])
    assert exc.value.code == AgentErrorCode.ACCESS_DENIED.value


def test_rejects_fake_guardrail_service(infra):
    with pytest.raises(AgentException) as exc:
        executor(infra, guardrails=Mock())
    assert exc.value.code == AgentErrorCode.GUARDRAIL_UNAVAILABLE.value


def test_existing_guardrail_service_accepted(infra, monkeypatch):
    service = GuardrailService()
    exec_ = executor(infra, guardrails=service)
    install(monkeypatch, AgentToolName.GET_ACCOUNTS, Mock(return_value=ok(exec_.context)))
    assert exec_.execute(tool_name="get_accounts", arguments_json="{}").state is State.SUCCEEDED


@pytest.mark.parametrize("field,value", [
    ("user_id", uuid4()), ("context", {}), ("idempotency_key", uuid4()),
    ("completed_calls", 0), ("service", Mock()), ("result", {}),
])
def test_no_model_controlled_execution_metadata(infra, field, value):
    exec_ = executor(infra)
    with pytest.raises(TypeError):
        exec_.execute(tool_name="get_accounts", arguments_json="{}", **{field: value})
    assert exec_.budget_snapshot().used_calls == 0
    assert not infra[3]


@pytest.mark.parametrize("name,payload,code", [
    ("execute_transfer", "{}", AgentErrorCode.ACCESS_DENIED),
    ("get_accounts", "{", AgentErrorCode.INVALID_LLM_RESPONSE),
    ("get_accounts", '{"user_id":"foreign"}', AgentErrorCode.INVALID_LLM_RESPONSE),
])
def test_rejections_use_audited_path(infra, name, payload, code):
    exec_ = executor(infra)
    denied(exec_, code, name, payload)
    assert infra[1].call_count >= 1
    assert not infra[3]
    assert exec_.evidence_snapshot().records[-1].state is State.BLOCKED


def test_no_transfer_without_trusted_binding(infra):
    exec_ = executor(infra)
    denied(exec_, AgentErrorCode.ACCESS_DENIED, "initiate_transfer", transfer_args().model_dump_json())
    assert not infra[3]
    assert not exec_.requires_reconciliation


def test_audit_failure_and_timeout_block_dispatch(infra):
    exec_ = executor(infra)
    infra[1].side_effect = GuardrailAuditError("PRIVATE_DB_ERROR")
    denied(exec_, AgentErrorCode.GUARDRAIL_UNAVAILABLE)
    infra[1].side_effect = lambda record: record.event_id
    infra[2].side_effect = AgentException(AgentErrorCode.TIMEOUT)
    denied(exec_, AgentErrorCode.TIMEOUT)
    assert not infra[3]
    assert all(r.state is State.BLOCKED for r in exec_.evidence_snapshot().records)


def test_budget_not_reset_between_calls(infra, monkeypatch):
    exec_ = executor(infra)
    handler = Mock(return_value=ok(exec_.context))
    install(monkeypatch, AgentToolName.GET_ACCOUNTS, handler)
    for _ in range(5):
        exec_.execute(tool_name="get_accounts", arguments_json="{}")
    denied(exec_, AgentErrorCode.RATE_LIMIT_EXCEEDED)
    assert handler.call_count == 5
    assert exec_.budget_snapshot().used_calls == 5
    assert len(exec_.evidence_snapshot().records) == 6
    assert all(db.closed for db in infra[3])


def test_overlap_rejected_inside_handler(infra, monkeypatch):
    exec_ = executor(infra)

    def handle(**kwargs):
        denied(exec_, AgentErrorCode.CONVERSATION_BUSY)
        return ok(exec_.context)

    install(monkeypatch, AgentToolName.GET_ACCOUNTS, handle)
    result = exec_.execute(tool_name="get_accounts", arguments_json="{}")
    assert result.state is State.SUCCEEDED
    assert len(infra[3]) == 1
    assert exec_.evidence_snapshot().records[1].state is State.BLOCKED


def test_transfer_repeated_operation_blocked(infra, monkeypatch):
    args, op_id = transfer_args(), uuid4()
    exec_ = executor(infra, trusted_operation_id=op_id, trusted_transfer_arguments=args)
    handler = Mock(return_value=transfer_success(exec_.context, args))
    install(monkeypatch, AgentToolName.INITIATE_TRANSFER, handler)
    payload = args.model_dump_json()
    assert exec_.execute(tool_name="initiate_transfer", arguments_json=payload).requires_reconciliation
    denied(exec_, AgentErrorCode.ACCESS_DENIED, "initiate_transfer", payload)
    handler.assert_called_once()
    assert exec_.reconciliation_operation_id == op_id


@pytest.mark.parametrize("kind", ["typed_failure", "exception", "invalid_result", "late_timeout"])
def test_uncertain_transfer_keeps_recovery_information(infra, monkeypatch, kind):
    args, op_id = transfer_args(), uuid4()
    exec_ = executor(infra, trusted_operation_id=op_id, trusted_transfer_arguments=args)
    result = transfer_success(exec_.context, args)
    if kind == "typed_failure":
        handler = Mock(return_value=ToolFailure(
            request_id=exec_.context.request_id, tool_name=AgentToolName.INITIATE_TRANSFER,
            error_code=ToolErrorCode.CONFLICT,
        ))
    elif kind == "exception":
        handler = Mock(side_effect=RuntimeError("PRIVATE_FAILURE"))
    elif kind == "invalid_result":
        handler = Mock(return_value=result.model_copy(update={"request_id": uuid4()}))
    else:
        handler = Mock(return_value=result)
        infra[2].side_effect = [None] * 4 + [AgentException(AgentErrorCode.TIMEOUT)]
    install(monkeypatch, AgentToolName.INITIATE_TRANSFER, handler)
    if kind == "typed_failure":
        outcome = exec_.execute(tool_name="initiate_transfer", arguments_json=args.model_dump_json())
        assert outcome.state is State.UNCERTAIN
        assert outcome.requires_reconciliation
    else:
        denied(exec_, AgentErrorCode.TIMEOUT if kind == "late_timeout" else AgentErrorCode.INTERNAL_ERROR,
            "initiate_transfer", args.model_dump_json())
    assert exec_.requires_reconciliation
    assert exec_.reconciliation_operation_id == op_id
    assert exec_.evidence_snapshot().records[-1].state is State.UNCERTAIN
    assert not exec_.budget_snapshot().active
    assert infra[3][0].closed
    handler.assert_called_once()


@pytest.mark.parametrize("kind", ["missing", "wrong_state", "wrong_request", "wrong_result"])
def test_evidence_mismatch_prevents_release(infra, monkeypatch, kind):
    exec_ = executor(infra)
    install(monkeypatch, AgentToolName.GET_ACCOUNTS, Mock(return_value=ok(exec_.context)))
    original = SecureToolExecutor.evidence_snapshot

    def tampered(self):
        snap = original(self)
        if kind == "missing":
            return replace(snap, records=())
        change = {
            "wrong_state": {"state": State.BLOCKED},
            "wrong_request": {"request_id": uuid4()},
            "wrong_result": {"result": None},
        }[kind]
        return replace(snap, records=(replace(snap.records[0], **change),))

    monkeypatch.setattr(SecureToolExecutor, "evidence_snapshot", tampered)
    denied(exec_, AgentErrorCode.INTERNAL_ERROR)
    assert not exec_.budget_snapshot().active
    assert infra[3][0].closed

def test_result_is_detached_from_evidence(infra, monkeypatch):
    exec_ = executor(infra)
    install(monkeypatch, AgentToolName.GET_ACCOUNTS, Mock(return_value=ok(exec_.context)))
    outcome = exec_.execute(tool_name="get_accounts", arguments_json="{}")
    with pytest.raises(FrozenInstanceError):
        outcome.state = State.BLOCKED
    object.__setattr__(outcome.result, "status", "CORRUPT")
    assert exec_.evidence_snapshot().records[0].result.status == "SUCCESS"

def test_read_failure_remains_typed(infra, monkeypatch):
    exec_ = executor(infra)
    failure = ToolFailure(request_id=exec_.context.request_id,
                        tool_name=AgentToolName.GET_ACCOUNTS, error_code=ToolErrorCode.NOT_FOUND)
    install(monkeypatch, AgentToolName.GET_ACCOUNTS, Mock(return_value=failure))
    outcome = exec_.execute(tool_name="get_accounts", arguments_json="{}")
    assert outcome.state is State.FAILED
    assert outcome.result == failure
    assert not outcome.requires_reconciliation
