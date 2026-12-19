from dataclasses import FrozenInstanceError, replace
from decimal import Decimal
from types import MappingProxyType
from unittest.mock import Mock
from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

import app.agents.tools.banking_service_dispatch as dispatch
import app.agents.tools.tool_execution_evidence as evidence
import app.agents.tools.tool_registry as registry
from app.agents.tools.audited_tool_validation import AuditedToolValidator
from app.agents.tools.financial_mutation_guard import TrustedTransferOperation
from app.agents.tools.tool_authorization import ToolAuthorization
from app.models import TransactionStatus, User, UserRole
from app.schemas.agent_error import AgentErrorCode, AgentException
from app.schemas.agent_tool import AgentToolName, InitiateTransferArguments
from app.schemas.agent_tool_result import (
    AccountsSuccess, GetAccountsResult, InitiateTransferSuccess,
    InitiateTransferResult, TransactionSummary, ToolErrorCode, ToolFailure,
)
from app.services.guardrail_audit_service import GuardrailAuditError, GuardrailAuditService
from app.services.guardrail_service import GuardrailService

pytestmark = pytest.mark.unit
State = evidence.ToolExecutionState


@pytest.fixture
def infra(monkeypatch):
    user = User(id=uuid4(), full_name="Evidence Customer", email="evidence@example.com",
                password_hash="test", role=UserRole.CUSTOMER.value, is_active=True)
    auth = ToolAuthorization(authenticated_user=user, request_id=str(uuid4()),
                             conversation_id=uuid4(), conversation_owner_id=user.id)
    persist = Mock(side_effect=lambda record: record.event_id)
    monkeypatch.setattr(GuardrailAuditService, "record_independent", persist)
    clock = Mock(return_value=None)
    validator = AuditedToolValidator(
        authorization=auth, check_deadline=clock, guardrails=GuardrailService(),
    )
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
    return auth.context, validator, sessions, persist, clock


def snapshot(infra):
    return infra[1].evidence_snapshot(context=infra[0])


def install(monkeypatch, name, handler):
    entries = dict(registry._BANKING_TOOL_REGISTRY)
    entries[name] = replace(entries[name], handler=handler)
    monkeypatch.setattr(registry, "_BANKING_TOOL_REGISTRY", MappingProxyType(entries))


def read_success(context):
    return AccountsSuccess(
        request_id=context.request_id, tool_name=AgentToolName.GET_ACCOUNTS,
        data=GetAccountsResult(accounts=()),
    )


def call(infra, *, name="get_accounts", payload="{}", context=None, operation=None):
    dispatcher = dispatch.BankingServiceDispatcher(
        validator=infra[1], mutation_operation=operation,
    )
    return dispatcher.dispatch(
        context=infra[0] if context is None else context,
        tool_name=name, arguments_json=payload,
    )


def transfer(infra):
    args = InitiateTransferArguments(
        source_account_id=str(uuid4()), beneficiary_id=str(uuid4()),
        amount="500.25", description="Rent payment",
    )
    operation = TrustedTransferOperation(context=infra[0], operation_id=uuid4(), arguments=args)
    return args, operation


def transfer_result(context):
    return InitiateTransferSuccess(
        request_id=context.request_id, tool_name=AgentToolName.INITIATE_TRANSFER,
        data=InitiateTransferResult(transaction=TransactionSummary(
            transaction_id=uuid4(), amount=Decimal("500.25"), currency="INR",
            status=TransactionStatus.PENDING,
        )),
    )


def test_attempt_dispatched_success_lifecycle(infra, monkeypatch):
    ctx, validator, sessions, persist, _ = infra

    def audited(record):
        assert snapshot(infra).records[-1].state is State.ATTEMPTED
        return record.event_id

    persist.side_effect = audited

    def handler(**kwargs):
        record = snapshot(infra).records[-1]
        assert record.state is State.DISPATCHED
        assert record.dispatched and record.attempt_number == 1
        assert record.result is None
        return read_success(ctx)

    install(monkeypatch, AgentToolName.GET_ACCOUNTS, handler)
    with call(infra) as pending:
        record = snapshot(infra).records[-1]
        assert record.state is State.SUCCEEDED
        assert record.evidence_id == pending.evidence_id
        assert record.result == pending.result and record.result is not pending.result
        assert record.request_id == ctx.request_id
        assert record.user_id == ctx.user_id and record.conversation_id == ctx.conversation_id
        assert sessions[0].closed
        assert validator.snapshot().active
    assert not validator.snapshot().active


@pytest.mark.parametrize("name,payload", [
    ("execute_transfer", "{}"), ("PRIVATE_TOOL_NAME", "{}"),
    ("get_accounts", "{"), ("get_accounts", '{"user_id":"PRIVATE_DATA"}'),
])
def test_blocked_proposal_has_no_result_or_raw_input(infra, name, payload):
    with pytest.raises(AgentException):
        with call(infra, name=name, payload=payload):
            pytest.fail("Blocked call escaped")
    record = snapshot(infra).records[-1]
    assert record.state is State.BLOCKED
    assert not record.dispatched and record.result is None
    assert not infra[2]
    assert "PRIVATE" not in repr(record)
    if name != "get_accounts":
        assert record.proposed_tool is None


def test_foreign_context_not_attributed_and_snapshot_denied(infra):
    foreign = replace(infra[0])
    with pytest.raises(AgentException):
        with call(infra, context=foreign):
            pytest.fail("Foreign context dispatched")
    assert snapshot(infra).records == ()
    with pytest.raises(AgentException):
        infra[1].evidence_snapshot(context=foreign)
    assert infra[3].call_count == 1


def test_audit_failure_never_dispatched(infra):
    infra[3].side_effect = GuardrailAuditError("PRIVATE_DB_FAILURE")
    with pytest.raises(AgentException):
        with call(infra):
            pytest.fail("Unaudited result released")
    record = snapshot(infra).records[-1]
    assert record.state is State.BLOCKED and not record.dispatched
    assert record.error_code is AgentErrorCode.GUARDRAIL_UNAVAILABLE
    assert not infra[2]


def test_typed_read_failure(infra, monkeypatch):
    failure = ToolFailure(request_id=infra[0].request_id,
                          tool_name=AgentToolName.GET_ACCOUNTS,
                          error_code=ToolErrorCode.NOT_FOUND)
    install(monkeypatch, AgentToolName.GET_ACCOUNTS, Mock(return_value=failure))
    with call(infra) as pending:
        record = snapshot(infra).records[-1]
        assert record.state is State.FAILED
        assert record.dispatched and record.result == pending.result == failure
        assert not record.requires_reconciliation


@pytest.mark.parametrize("kind", ["wrong_request", "untyped", "exception", "cancel"])
def test_unverified_read_never_creates_success(infra, monkeypatch, kind):
    if kind == "cancel":
        class Cancel(BaseException):
            pass
        handler = Mock(side_effect=Cancel())
        raised = Cancel
    elif kind == "exception":
        handler = Mock(side_effect=RuntimeError("PRIVATE_ERROR"))
        raised = AgentException
    else:
        raw = {} if kind == "untyped" else read_success(infra[0]).model_copy(update={"request_id": uuid4()})
        handler = Mock(return_value=raw)
        raised = AgentException
    install(monkeypatch, AgentToolName.GET_ACCOUNTS, handler)
    with pytest.raises(raised):
        with call(infra):
            pytest.fail("Unverified result released")
    record = snapshot(infra).records[-1]
    assert record.state is State.FAILED and record.dispatched
    assert record.result is None
    assert "PRIVATE_ERROR" not in repr(record)
    assert infra[2][0].closed
    assert not infra[1].snapshot().active


def test_transfer_verified_result_not_settlement(infra, monkeypatch):
    args, op = transfer(infra)
    install(monkeypatch, AgentToolName.INITIATE_TRANSFER, Mock(return_value=transfer_result(infra[0])))
    with call(infra, name="initiate_transfer", payload=args.model_dump_json(), operation=op) as pending:
        record = snapshot(infra).records[-1]
        assert record.state is State.SUCCEEDED and record.dispatched
        assert record.result.data.transaction.status is TransactionStatus.PENDING
        assert record.operation_id == op.operation_id
        assert record.requires_reconciliation and op.requires_reconciliation
        assert record.evidence_id == pending.evidence_id
        assert str(op.idempotency_key) not in repr(record)
        assert "Rent payment" not in repr(record)


def test_transfer_failure_is_uncertain(infra, monkeypatch):
    args, op = transfer(infra)
    failure = ToolFailure(request_id=infra[0].request_id,
                          tool_name=AgentToolName.INITIATE_TRANSFER,
                          error_code=ToolErrorCode.CONFLICT)
    handler = Mock(return_value=failure)
    install(monkeypatch, AgentToolName.INITIATE_TRANSFER, handler)
    with call(infra, name="initiate_transfer", payload=args.model_dump_json(), operation=op):
        record = snapshot(infra).records[-1]
        assert record.state is State.UNCERTAIN and record.result == failure
        assert record.requires_reconciliation
    with pytest.raises(AgentException):
        with call(infra, name="initiate_transfer", payload=args.model_dump_json(), operation=op):
            pytest.fail("Repeated mutation")
    assert snapshot(infra).records[-1].state is State.BLOCKED
    handler.assert_called_once()


@pytest.mark.parametrize("kind", ["bad_result", "timeout", "evidence_error"])
def test_transfer_uncertainty_retained_on_post_dispatch_failure(infra, monkeypatch, kind):
    args, op = transfer(infra)
    result = transfer_result(infra[0])
    if kind == "bad_result":
        result = result.model_copy(update={"request_id": uuid4()})
    if kind == "timeout":
        infra[4].side_effect = [None] * 4 + [AgentException(AgentErrorCode.TIMEOUT)]
    if kind == "evidence_error":
        monkeypatch.setattr(evidence._EvidenceAttempt, "complete", Mock(side_effect=RuntimeError("PRIVATE_EVIDENCE")))
    handler = Mock(return_value=result)
    install(monkeypatch, AgentToolName.INITIATE_TRANSFER, handler)
    with pytest.raises(AgentException):
        with call(infra, name="initiate_transfer", payload=args.model_dump_json(), operation=op):
            pytest.fail("Unverified mutation result released")
    record = snapshot(infra).records[-1]
    assert record.state is State.UNCERTAIN and record.result is None
    assert record.requires_reconciliation and op.requires_reconciliation
    handler.assert_called_once()
    assert infra[2][0].closed


def test_snapshot_is_immutable_and_detached(infra, monkeypatch):
    install(monkeypatch, AgentToolName.GET_ACCOUNTS, Mock(return_value=read_success(infra[0])))
    with call(infra) as pending:
        first = snapshot(infra)
        with pytest.raises(FrozenInstanceError):
            first.records[0].state = State.BLOCKED
        object.__setattr__(first.records[0].result, "status", "CORRUPT")
        object.__setattr__(pending.result, "status", "CORRUPT")
        assert snapshot(infra).records[0].result.status == "SUCCESS"


def test_downstream_failure_does_not_relabel_verified_result(infra, monkeypatch):
    install(monkeypatch, AgentToolName.GET_ACCOUNTS, Mock(return_value=read_success(infra[0])))
    with pytest.raises(RuntimeError):
        with call(infra):
            raise RuntimeError("downstream")
    assert snapshot(infra).records[-1].state is State.SUCCEEDED
    assert not infra[1].snapshot().active


def test_shared_ledger_and_budget_denial(infra, monkeypatch):
    handler = Mock(return_value=read_success(infra[0]))
    install(monkeypatch, AgentToolName.GET_ACCOUNTS, handler)
    for i in range(5):
        with call(infra):
            assert snapshot(infra).records[-1].attempt_number == i + 1
    with pytest.raises(AgentException):
        with call(infra):
            pytest.fail("Budget bypass")
    records = snapshot(infra).records
    assert len(records) == 6
    assert records[-1].state is State.BLOCKED
    assert records[-1].error_code is AgentErrorCode.RATE_LIMIT_EXCEEDED
    assert len({r.evidence_id for r in records}) == 6
    assert handler.call_count == 5


def test_overlapping_denial_and_success_kept_separately(infra, monkeypatch):
    install(monkeypatch, AgentToolName.GET_ACCOUNTS, Mock(return_value=read_success(infra[0])))
    with call(infra):
        with pytest.raises(AgentException):
            with call(infra):
                pytest.fail("Overlap bypass")
    first, second = snapshot(infra).records
    assert first.state is State.SUCCEEDED
    assert second.state is State.BLOCKED
    assert second.error_code is AgentErrorCode.CONVERSATION_BUSY


def test_evidence_capacity_fails_closed(infra, monkeypatch):
    # Exercise bounded denial capture independently of budget exhaustion.
    ledger = infra[1]._evidence
    ledger._limit = 1
    with pytest.raises(AgentException):
        with call(infra, name="unknown"):
            pytest.fail("Unknown tool")
    handler = Mock(return_value=read_success(infra[0]))
    install(monkeypatch, AgentToolName.GET_ACCOUNTS, handler)
    with pytest.raises(AgentException):
        with call(infra):
            pytest.fail("Unrecorded execution")
    snap = snapshot(infra)
    assert len(snap.records) == 1 and snap.omitted_attempts == 1
    assert snap.records[0].state is State.BLOCKED
    handler.assert_not_called()
    assert not infra[2]
