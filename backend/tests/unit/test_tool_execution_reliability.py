import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextvars import ContextVar
from dataclasses import replace
from decimal import Decimal
from threading import Event, get_ident
from types import MappingProxyType
from unittest.mock import Mock
from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

import app.agents.tools.banking_service_dispatch as dispatch
import app.agents.tools.tool_registry as registry
from app.agents.tools.secure_tool_executor import SecureToolExecutor
from app.agents.tools.tool_authorization import ToolAuthorization
from app.agents.tools.tool_execution_evidence import ToolExecutionState as State
from app.models import User, UserRole, TransactionStatus
from app.schemas.agent_error import AgentErrorCode, AgentException
from app.schemas.agent_tool import AgentToolName, InitiateTransferArguments
from app.schemas.agent_tool_result import (
    AccountsSuccess, GetAccountsResult, InitiateTransferSuccess,
    InitiateTransferResult, TransactionSummary,
)
from app.services.guardrail_audit_service import GuardrailAuditError, GuardrailAuditService

pytestmark = pytest.mark.unit


@pytest.fixture
def infra(monkeypatch):
    user = User(id=uuid4(), full_name="Reliability Customer", email="reliability@example.com",
                password_hash="test-only-hash", role=UserRole.CUSTOMER.value, is_active=True)
    auth = ToolAuthorization(authenticated_user=user, request_id=str(uuid4()),
                             conversation_id=uuid4(), conversation_owner_id=user.id)
    persist = Mock(side_effect=lambda record: record.event_id)
    monkeypatch.setattr(GuardrailAuditService, "record_independent", persist)
    clock = Mock(return_value=None)
    sessions = []

    class TrackingSession(Session):
        def __init__(self):
            super().__init__()
            self.created_thread = get_ident()
            self.closed_thread = None

        def close(self):
            super().close()
            self.closed_thread = get_ident()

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


def ok(exec_):
    return AccountsSuccess(request_id=exec_.context.request_id, tool_name=AgentToolName.GET_ACCOUNTS,
                        data=GetAccountsResult(accounts=()))


def transfer(infra):
    args = InitiateTransferArguments(
        source_account_id=str(uuid4()), beneficiary_id=str(uuid4()),
        amount="500.25", description="Rent payment",
    )
    op_id = uuid4()
    exec_ = executor(infra, trusted_operation_id=op_id, trusted_transfer_arguments=args)
    result = InitiateTransferSuccess(
        request_id=exec_.context.request_id, tool_name=AgentToolName.INITIATE_TRANSFER,
        data=InitiateTransferResult(transaction=TransactionSummary(
            transaction_id=uuid4(), amount=Decimal("500.25"), currency="INR",
            status=TransactionStatus.PENDING,
        )),
    )
    return exec_, args, result, op_id


async def until(predicate):
    async def poll():
        while not predicate():
            await asyncio.sleep(0.001)
    await asyncio.wait_for(poll(), timeout=5)


def await_read(exec_):
    return exec_.execute_async(tool_name="get_accounts", arguments_json="{}")


def test_async_worker_uses_same_thread_for_session_and_handler(infra, monkeypatch):
    exec_ = executor(infra)
    parent = get_ident()
    trace = ContextVar("test_trace", default=None)
    trace.set("trusted trace")
    seen = []

    def handler(**kwargs):
        assert trace.get() == "trusted trace"
        seen.append(get_ident())
        return ok(exec_)

    install(monkeypatch, AgentToolName.GET_ACCOUNTS, handler)
    outcome = asyncio.run(await_read(exec_))
    assert outcome.state is State.SUCCEEDED
    assert seen[0] != parent
    assert infra[3][0].created_thread == infra[3][0].closed_thread == seen[0]
    assert not exec_.execution_pending and not exec_.budget_snapshot().active
    infra[1].assert_called_once()


@pytest.mark.parametrize("checkpoint,expected_state,has_result", [
    (4, State.FAILED, False),
    (5, State.SUCCEEDED, True),
])
def test_late_read_deadline_prevents_release(infra, monkeypatch, checkpoint, expected_state, has_result):
    exec_ = executor(infra)
    handler = Mock(return_value=ok(exec_))
    install(monkeypatch, AgentToolName.GET_ACCOUNTS, handler)
    infra[2].side_effect = [None] * checkpoint + [AgentException(AgentErrorCode.TIMEOUT)]
    with pytest.raises(AgentException) as exc:
        asyncio.run(await_read(exec_))
    assert exc.value.code == AgentErrorCode.TIMEOUT.value
    record = exec_.evidence_snapshot().records[-1]
    assert record.state is expected_state
    assert (record.result is not None) is has_result
    handler.assert_called_once()
    assert not exec_.execution_pending and not exec_.budget_snapshot().active
    assert infra[3][0].closed_thread is not None


def test_expired_before_worker_dispatch(infra, monkeypatch):
    exec_ = executor(infra)
    handler = Mock(return_value=ok(exec_))
    install(monkeypatch, AgentToolName.GET_ACCOUNTS, handler)
    infra[2].side_effect = AgentException(AgentErrorCode.TIMEOUT)
    with pytest.raises(AgentException) as exc:
        asyncio.run(await_read(exec_))
    assert exc.value.code == AgentErrorCode.TIMEOUT.value
    assert exec_.evidence_snapshot().records[-1].state is State.BLOCKED
    handler.assert_not_called()
    assert not infra[3] and not exec_.execution_pending


def test_cancel_queued_worker_never_invokes_banking_service(infra, monkeypatch):
    exec_ = executor(infra)
    handler = Mock(return_value=ok(exec_))
    install(monkeypatch, AgentToolName.GET_ACCOUNTS, handler)
    release = Event()
    occupied = Event()

    def blocker():
        occupied.set()
        assert release.wait(5)

    async def scenario():
        loop = asyncio.get_running_loop()
        loop.set_default_executor(ThreadPoolExecutor(max_workers=1))
        occupying = loop.run_in_executor(None, blocker)
        try:
            await until(occupied.is_set)
            task = asyncio.create_task(await_read(exec_))
            await until(lambda: exec_.execution_pending)
            task.cancel()
            await asyncio.sleep(0)
            assert not task.done() and exec_.execution_pending
            task.cancel()
            await asyncio.sleep(0)
            assert not task.done()
            release.set()
            with pytest.raises(asyncio.CancelledError):
                await task
            await occupying
        finally:
            release.set()

    asyncio.run(scenario())
    handler.assert_not_called()
    assert not infra[3] and not exec_.execution_pending
    assert exec_.evidence_snapshot().records[-1].state is State.BLOCKED
    assert exec_.budget_snapshot().used_calls == 0


@pytest.mark.parametrize("mutation", [False, True])
def test_cancel_running_worker_drains_and_keeps_reconciliation(infra, monkeypatch, mutation):
    if mutation:
        exec_, args, result, op_id = transfer(infra)
        name, payload = AgentToolName.INITIATE_TRANSFER, args.model_dump_json()
    else:
        exec_ = executor(infra)
        name, payload, result = AgentToolName.GET_ACCOUNTS, "{}", ok(exec_)
        op_id = None
    started, release = Event(), Event()

    def blocked_handler(**kwargs):
        started.set()
        assert release.wait(5)
        return result

    handler = Mock(side_effect=blocked_handler)
    install(monkeypatch, name, handler)

    async def scenario():
        task = asyncio.create_task(exec_.execute_async(tool_name=name.value, arguments_json=payload))
        try:
            await until(started.is_set)
            task.cancel()
            await asyncio.sleep(0)
            assert not task.done()
            assert exec_.execution_pending and exec_.budget_snapshot().active
            # Overlapping async calls are audited and denied, not queued as new work.
            with pytest.raises(AgentException) as exc:
                await await_read(exec_)
            assert exc.value.code == AgentErrorCode.CONVERSATION_BUSY.value
            task.cancel()
            await asyncio.sleep(0)
            assert not task.done()
            assert infra[3][0].closed_thread is None
        finally:
            release.set()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(scenario())
    handler.assert_called_once()
    first, overlap = exec_.evidence_snapshot().records
    assert first.state is (State.UNCERTAIN if mutation else State.FAILED)
    assert first.result is None
    assert overlap.state is State.BLOCKED
    assert exec_.requires_reconciliation is mutation
    assert exec_.reconciliation_operation_id == op_id
    assert infra[3][0].closed_thread is not None
    assert not exec_.execution_pending and not exec_.budget_snapshot().active


def test_queued_overlap_cannot_dispatch_when_thread_becomes_free(infra, monkeypatch):
    exec_ = executor(infra)
    handler = Mock(return_value=ok(exec_))
    install(monkeypatch, AgentToolName.GET_ACCOUNTS, handler)
    released, occupied = Event(), Event()

    def blocker():
        occupied.set()
        assert released.wait(5)

    async def scenario():
        loop = asyncio.get_running_loop()
        loop.set_default_executor(ThreadPoolExecutor(max_workers=1))
        holding = loop.run_in_executor(None, blocker)
        try:
            await until(occupied.is_set)
            first = asyncio.create_task(await_read(exec_))
            await until(lambda: exec_.execution_pending)
            second = asyncio.create_task(await_read(exec_))
            await asyncio.sleep(0)
            released.set()
            assert (await first).state is State.SUCCEEDED
            with pytest.raises(AgentException) as exc:
                await second
            assert exc.value.code == AgentErrorCode.CONVERSATION_BUSY.value
            await holding
        finally:
            released.set()

    asyncio.run(scenario())
    handler.assert_called_once()
    assert len(infra[3]) == 1
    assert exec_.budget_snapshot().used_calls == 1


@pytest.mark.parametrize("kind", ["audit", "handler", "submission"])
def test_async_failure_never_retries_and_releases_gate(infra, monkeypatch, kind):
    exec_ = executor(infra)
    handler = Mock(return_value=ok(exec_))
    install(monkeypatch, AgentToolName.GET_ACCOUNTS, handler)
    if kind == "audit":
        infra[1].side_effect = GuardrailAuditError("PRIVATE_DB_ERROR")
        expected = AgentErrorCode.GUARDRAIL_UNAVAILABLE
    elif kind == "handler":
        handler.side_effect = RuntimeError("PRIVATE_HANDLER_ERROR")
        expected = AgentErrorCode.INTERNAL_ERROR
    else:
        expected = AgentErrorCode.INTERNAL_ERROR

    async def scenario():
        if kind == "submission":
            loop = asyncio.get_running_loop()
            monkeypatch.setattr(loop, "run_in_executor", Mock(side_effect=RuntimeError("PRIVATE_POOL_ERROR")))
        with pytest.raises(AgentException) as exc:
            await await_read(exec_)
        assert exc.value.code == expected.value
        assert "PRIVATE" not in str(exc.value)

    asyncio.run(scenario())
    assert handler.call_count == int(kind == "handler")
    assert not exec_.execution_pending and not exec_.budget_snapshot().active
    assert all(db.closed_thread is not None for db in infra[3])


def test_sync_and_async_share_budget_and_gate(infra, monkeypatch):
    exec_ = executor(infra)
    handler = Mock(return_value=ok(exec_))
    install(monkeypatch, AgentToolName.GET_ACCOUNTS, handler)
    exec_.execute(tool_name="get_accounts", arguments_json="{}")
    for _ in range(4):
        asyncio.run(await_read(exec_))
    with pytest.raises(AgentException) as exc:
        asyncio.run(await_read(exec_))
    assert exc.value.code == AgentErrorCode.RATE_LIMIT_EXCEEDED.value
    assert handler.call_count == 5
    assert not exec_.execution_pending


def test_cancellation_drain_retrieves_worker_exception_and_allows_next_read(infra, monkeypatch):
    exec_ = executor(infra)
    started, release = Event(), Event()

    def handler(**kwargs):
        started.set()
        assert release.wait(5)
        raise RuntimeError("PRIVATE_FAILURE")

    mock = Mock(side_effect=handler)
    install(monkeypatch, AgentToolName.GET_ACCOUNTS, mock)

    async def scenario():
        task = asyncio.create_task(await_read(exec_))
        try:
            await until(started.is_set)
            task.cancel()
            await asyncio.sleep(0)
            assert not task.done()
        finally:
            release.set()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert not exec_.execution_pending
        mock.side_effect = None
        mock.return_value = ok(exec_)
        assert (await await_read(exec_)).state is State.SUCCEEDED

    asyncio.run(scenario())
    assert mock.call_count == 2
    assert [r.state for r in exec_.evidence_snapshot().records] == [State.FAILED, State.SUCCEEDED]


def test_sync_call_rejected_while_async_submission_pending(infra, monkeypatch):
    exec_ = executor(infra)
    started, release = Event(), Event()

    def handler(**kwargs):
        started.set()
        assert release.wait(5)
        return ok(exec_)

    mock = Mock(side_effect=handler)
    install(monkeypatch, AgentToolName.GET_ACCOUNTS, mock)

    async def scenario():
        task = asyncio.create_task(await_read(exec_))
        try:
            await until(started.is_set)
            # Call the synchronous interface from another worker, not the loop.
            with pytest.raises(AgentException) as exc:
                await asyncio.to_thread(exec_.execute, tool_name="get_accounts", arguments_json="{}")
            assert exc.value.code == AgentErrorCode.CONVERSATION_BUSY.value
        finally:
            release.set()
        assert (await task).state is State.SUCCEEDED

    asyncio.run(scenario())
    mock.assert_called_once()
    assert not exec_.execution_pending
