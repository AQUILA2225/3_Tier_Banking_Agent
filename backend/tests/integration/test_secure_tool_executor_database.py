"""PostgreSQL integration tests for the assembled banking tool executor.

Reuse committed banking_data and test_engine fixtures. Only the session
factories are redirected to the isolated test database; the registry,
handlers, guardrails, auditing, services and repositories are real.
"""
import asyncio
import json
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from threading import Barrier
from uuid import uuid4

import pytest
from sqlalchemy import select, text
from sqlalchemy.orm import sessionmaker

import app.agents.tools.banking_service_dispatch as dispatch
from app.agents.tools.secure_tool_executor import SecureToolExecutor
from app.agents.tools.tool_authorization import ToolAuthorization
from app.agents.tools.tool_execution_evidence import ToolExecutionState as State
from app.models import (
    Account, AuditLog, FraudAssessment, Transaction, TransferConfirmation, User,
)
from app.schemas.agent_error import AgentErrorCode, AgentException
from app.schemas.agent_tool import InitiateTransferArguments
from app.schemas.agent_tool_result import (
    AccountsSuccess, BalanceSuccess, BeneficiariesSuccess, HistorySuccess,
    InitiateTransferSuccess, TransactionStatusSuccess, ToolErrorCode, ToolFailure,
)
from app.services import guardrail_audit_service as audit_module
from app.services.guardrail_audit_service import GuardrailAuditService
from tests.integration.test_concurrent_transfers import (
    banking_data, create_session, read_balances,
)

pytestmark = pytest.mark.integration
PRIVATE = "synthetic-private-test-marker-9714"


@pytest.fixture(autouse=True)
def isolated_factories(test_engine, monkeypatch):
    with test_engine.connect() as connection:
        identity = tuple(connection.execute(text(
            "select current_database(), current_user"
        )).one())
    assert identity == ("banking_agent_test_db", "banking_test_app")
    factory = sessionmaker(
        bind=test_engine, autoflush=False, expire_on_commit=False,
    )
    monkeypatch.setattr(dispatch, "SessionLocal", factory)
    monkeypatch.setattr(audit_module, "SessionLocal", factory)
    return factory


def executor(engine, user_id, *, operation_id=None, arguments=None):
    with create_session(engine) as db:
        user = db.get(User, user_id)
        assert user is not None
        db.expunge(user)
    auth = ToolAuthorization(
        authenticated_user=user, request_id=str(uuid4()),
        conversation_id=uuid4(), conversation_owner_id=user_id,
    )
    return SecureToolExecutor(
        authorization=auth, check_deadline=lambda: None,
        trusted_operation_id=operation_id, trusted_transfer_arguments=arguments,
    )


def transfer_args(data, *, amount="500.25", reverse=False):
    return InitiateTransferArguments(
        source_account_id=str(data["destination_id" if reverse else "source_id"]),
        beneficiary_id=str(data["reverse_beneficiary_id" if reverse else "beneficiary_id"]),
        amount=amount, description="Rent payment",
    )


def invoke(agent, name, payload="{}"):
    return agent.execute(tool_name=name, arguments_json=payload)


def transfer(agent, args):
    return invoke(agent, "initiate_transfer", args.model_dump_json())


def bound(engine, data, *, operation_id=None, args=None, reverse=False):
    args = args if args is not None else transfer_args(data, reverse=reverse)
    operation_id = operation_id if operation_id is not None else uuid4()
    return executor(
        engine, data["recipient_id" if reverse else "customer_id"],
        operation_id=operation_id, arguments=args,
    ), args, operation_id


def audit_rows(engine, agent):
    with create_session(engine) as db:
        return db.scalars(select(AuditLog).where(
            AuditLog.request_id == agent.context.request_id,
            AuditLog.entity_type == "GUARDRAIL",
        )).all()


def assert_audits(engine, agent, *, allowed, blocked=0):
    rows = audit_rows(engine, agent)
    assert len(rows) == allowed + blocked
    assert all(row.user_id == agent.context.user_id for row in rows)
    assert all(row.event_details["stage"] == "TOOL" for row in rows)
    assert sum(row.event_details["decision"] == "ALLOW" for row in rows) == allowed
    assert sum(row.event_details["decision"] == "BLOCK" for row in rows) == blocked
    assert all(row.event_details["category"] == "GUARDRAIL_SECURITY" for row in rows)
    assert all(PRIVATE not in repr(row.event_details) for row in rows)
    assert len({row.id for row in rows}) == len(rows)


def assert_success(agent, outcome, expected):
    assert type(outcome.result) is expected
    assert outcome.state is State.SUCCEEDED
    requires_reconciliation = expected is InitiateTransferSuccess
    assert outcome.requires_reconciliation is requires_reconciliation
    assert outcome.result.request_id == agent.context.request_id
    record = agent.evidence_snapshot().records[-1]
    assert record.evidence_id == outcome.evidence_id
    assert record.state is State.SUCCEEDED
    assert record.dispatched
    assert record.result == outcome.result
    assert record.requires_reconciliation is requires_reconciliation
    assert agent.requires_reconciliation is requires_reconciliation
    assert not agent.execution_pending
    assert not agent.budget_snapshot().active
    return outcome.result.data


def assert_transfer_persisted(engine, data, transaction_id, *, amount=Decimal("500.25")):
    with create_session(engine) as db:
        rows = db.scalars(select(Transaction).where(
            Transaction.initiated_by == data["customer_id"],
        )).all()
        row, = rows
        assert row.id == transaction_id
        assert row.source_account_id == data["source_id"]
        assert row.beneficiary_id == data["beneficiary_id"]
        assert row.destination_account_id == data["destination_id"]
        assert row.amount == amount
        assert row.status in {"PENDING", "PENDING_REVIEW"}
        assert row.idempotency_key is not None
        assessments = db.scalars(select(FraudAssessment).where(
            FraudAssessment.transaction_id == row.id,
        )).all()
        assert len(assessments) == 1
        confirmation, = db.scalars(select(TransferConfirmation).where(
            TransferConfirmation.transaction_id == row.id,
        )).all()
        assert confirmation.confirmed_at is None
        assert confirmation.consumed_at is None
        initiated = db.scalars(select(AuditLog).where(
            AuditLog.transaction_id == row.id,
            AuditLog.action == "TRANSFER_INITIATED",
        )).all()
        assert len(initiated) == 1
    assert read_balances(engine, data) == (Decimal("100000.00"), Decimal("100000.00"))


def assert_no_transfer(engine, data):
    with create_session(engine) as db:
        assert not db.scalars(select(Transaction.id).where(
            Transaction.initiated_by.in_((data["customer_id"], data["recipient_id"])),
        )).all()
    assert read_balances(engine, data) == (Decimal("100000.00"), Decimal("100000.00"))


def test_all_six_tools_real_database(test_engine, banking_data):
    data = banking_data
    writer, args, _ = bound(test_engine, data)
    summary = assert_success(writer, transfer(writer, args), InitiateTransferSuccess).transaction
    assert_transfer_persisted(test_engine, data, summary.transaction_id)
    assert_audits(test_engine, writer, allowed=1)

    reader = executor(test_engine, data["customer_id"])
    accounts = assert_success(reader, invoke(reader, "get_accounts"), AccountsSuccess)
    account, = accounts.accounts
    assert account.account_id == data["source_id"]
    with create_session(test_engine) as db:
        full_number = db.get(Account, data["source_id"]).account_number
    assert account.masked_account_number == "****" + full_number[-4:]
    assert full_number not in accounts.model_dump_json()
    balance = assert_success(reader, invoke(reader, "get_account_balance",
        json.dumps({"account_id": str(data["source_id"])})), BalanceSuccess)
    assert balance.account.balance == Decimal("100000.00")
    beneficiaries = assert_success(reader, invoke(reader, "get_beneficiaries"), BeneficiariesSuccess)
    beneficiary, = beneficiaries.beneficiaries
    assert beneficiary.beneficiary_id == data["beneficiary_id"]
    history = assert_success(reader, invoke(reader, "get_transaction_history",
        '{"limit":10,"offset":0}'), HistorySuccess)
    assert history.total == 1
    assert history.transactions == (summary,)
    status = assert_success(reader, invoke(reader, "get_transaction_status",
        json.dumps({"transaction_id": str(summary.transaction_id)})), TransactionStatusSuccess)
    assert status.transaction == summary
    assert reader.budget_snapshot().used_calls == 5
    assert_audits(test_engine, reader, allowed=5)
    assert_transfer_persisted(test_engine, data, summary.transaction_id)

def test_cross_customer_reads(test_engine, banking_data):
    data = banking_data
    writer, args, _ = bound(test_engine, data)
    summary = assert_success(writer, transfer(writer, args), InitiateTransferSuccess).transaction
    other = executor(test_engine, data["recipient_id"])
    accounts = assert_success(other, invoke(other, "get_accounts"), AccountsSuccess)
    assert {a.account_id for a in accounts.accounts} == {data["destination_id"]}
    beneficiaries = assert_success(other, invoke(other, "get_beneficiaries"), BeneficiariesSuccess)
    assert {b.beneficiary_id for b in beneficiaries.beneficiaries} == {data["reverse_beneficiary_id"]}
    history = assert_success(other, invoke(other, "get_transaction_history"), HistorySuccess)
    assert history.total == 0
    assert not history.transactions
    for name, payload in (
        ("get_account_balance", {"account_id": str(data["source_id"])}),
        ("get_transaction_status", {"transaction_id": str(summary.transaction_id)}),
    ):
        result = invoke(other, name, json.dumps(payload))
        assert type(result.result) is ToolFailure
        assert result.result.error_code is ToolErrorCode.NOT_FOUND
        assert result.state is State.FAILED
        assert not result.requires_reconciliation
    assert_audits(test_engine, other, allowed=5)
    assert_transfer_persisted(test_engine, data, summary.transaction_id)

@pytest.mark.parametrize("name,payload", [
    ("execute_transfer", "{}"),
    ("get_accounts", '{"user_id":"' + PRIVATE + '"}'),
    ("get_transaction_history", '{"limit":10,"limit":20}'),
    ("initiate_transfer", '{"idempotency_key":"' + PRIVATE + '"}'),
])
def test_blocked_proposals_persist_audit_without_banking_session(
    test_engine, banking_data, monkeypatch, name, payload,
):
    agent = executor(test_engine, banking_data["customer_id"])
    def forbidden_session():
        pytest.fail("Blocked proposal opened a banking session")
    monkeypatch.setattr(dispatch, "SessionLocal", forbidden_session)
    with pytest.raises(AgentException):
        invoke(agent, name, payload)
    assert_audits(test_engine, agent, allowed=0, blocked=1)
    record = agent.evidence_snapshot().records[-1]
    assert record.state is State.BLOCKED
    assert not record.dispatched
    assert_no_transfer(test_engine, banking_data)

def test_audit_is_committed_before_dispatch(test_engine, banking_data, isolated_factories, monkeypatch):
    agent = executor(test_engine, banking_data["customer_id"])
    calls = []
    def checked_factory():
        assert_audits(test_engine, agent, allowed=1)
        calls.append(True)
        return isolated_factories()
    monkeypatch.setattr(dispatch, "SessionLocal", checked_factory)
    assert_success(agent, invoke(agent, "get_accounts"), AccountsSuccess)
    assert calls == [True]

def test_real_audit_fk_failure_prevents_transfer(test_engine, banking_data, monkeypatch):
    agent, args, _ = bound(test_engine, banking_data)
    original = GuardrailAuditService.build_record
    def invalid_record(*args, **kwargs):
        # The real writer must flush and reject a nonexistent user FK.
        return original(*args, **kwargs).model_copy(update={"user_id": uuid4()})
    monkeypatch.setattr(GuardrailAuditService, "build_record", staticmethod(invalid_record))
    def forbidden_session():
        pytest.fail("Failed audit opened a banking session")
    monkeypatch.setattr(dispatch, "SessionLocal", forbidden_session)
    with pytest.raises(AgentException) as exc:
        transfer(agent, args)
    assert exc.value.code == AgentErrorCode.GUARDRAIL_UNAVAILABLE.value
    assert not audit_rows(test_engine, agent)
    assert not agent.evidence_snapshot().records[-1].dispatched
    assert not agent.requires_reconciliation
    assert_no_transfer(test_engine, banking_data)

def test_transfer_replay_and_conflicting_intent(test_engine, banking_data):
    first, args, op = bound(test_engine, banking_data)
    original = assert_success(first, transfer(first, args), InitiateTransferSuccess).transaction
    replay, _, _ = bound(test_engine, banking_data, operation_id=op, args=args)
    duplicate = assert_success(replay, transfer(replay, args), InitiateTransferSuccess).transaction
    assert duplicate == original
    changed = transfer_args(banking_data, amount="501.25")
    conflict, _, _ = bound(test_engine, banking_data, operation_id=op, args=changed)
    failure = transfer(conflict, changed)
    assert isinstance(failure.result, ToolFailure)
    assert failure.state is State.UNCERTAIN
    assert failure.requires_reconciliation
    assert conflict.reconciliation_operation_id == op
    for agent in (first, replay, conflict):
        assert_audits(test_engine, agent, allowed=1)
    assert_transfer_persisted(test_engine, banking_data, original.transaction_id)

def test_concurrent_replay_creates_single_transfer(test_engine, banking_data):
    first, args, op = bound(test_engine, banking_data)
    second, _, _ = bound(test_engine, banking_data, operation_id=op, args=args)
    barrier = Barrier(2)
    def worker(agent):
        barrier.wait(timeout=10)
        return transfer(agent, args)
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(worker, agent) for agent in (first, second)]
        one, two = [future.result(timeout=45) for future in futures]
    first_summary = assert_success(first, one, InitiateTransferSuccess).transaction
    second_summary = assert_success(second, two, InitiateTransferSuccess).transaction
    assert first_summary == second_summary
    assert_audits(test_engine, first, allowed=1)
    assert_audits(test_engine, second, allowed=1)
    assert_transfer_persisted(test_engine, banking_data, first_summary.transaction_id)

def test_async_executor_real_session(test_engine, banking_data):
    agent = executor(test_engine, banking_data["customer_id"])
    result = asyncio.run(agent.execute_async(tool_name="get_accounts", arguments_json="{}"))
    data = assert_success(agent, result, AccountsSuccess)
    assert {account.account_id for account in data.accounts} == {banking_data["source_id"]}
    assert_audits(test_engine, agent, allowed=1)

def test_exhausted_budget_persists_denial(test_engine, banking_data, monkeypatch):
    agent = executor(test_engine, banking_data["customer_id"])
    for _ in range(5):
        assert_success(agent, invoke(agent, "get_accounts"), AccountsSuccess)
    def forbidden_session():
        pytest.fail("Exhausted budget opened a banking session")
    monkeypatch.setattr(dispatch, "SessionLocal", forbidden_session)
    with pytest.raises(AgentException):
        invoke(agent, "get_accounts")
    assert_audits(test_engine, agent, allowed=5, blocked=1)
    assert not agent.evidence_snapshot().records[-1].dispatched
    assert_no_transfer(test_engine, banking_data)
