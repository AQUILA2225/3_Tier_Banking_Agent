from dataclasses import replace
from datetime import datetime, timezone
from decimal import Decimal
import json
from types import MappingProxyType
from unittest.mock import Mock
from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

import app.agents.tools.banking_service_dispatch as dispatch
import app.agents.tools.tool_registry as registry
from app.agents.tools.audited_tool_validation import AuditedToolValidator
from app.agents.tools.tool_authorization import ToolAuthorization
from app.agents.tools.tool_registry import get_tool_definition
from app.core.exceptions import NotFoundException
from app.models import AccountStatus, AccountType, TransactionStatus, User, UserRole
from app.schemas.account import AccountBalanceResponse, AccountListResponse
from app.schemas.agent_error import AgentErrorCode, AgentException
from app.schemas.agent_tool import AgentToolName
from app.schemas.agent_tool_result import ToolErrorCode, ToolFailure
from app.schemas.beneficiary import BeneficiaryListResponse
from app.schemas.transaction import TransactionListResponse, TransactionResponse
from app.schemas.guardrail import GuardrailDecision, GuardrailReasonCode
from app.services.account_service import AccountService
from app.services.beneficiary_service import BeneficiaryService
from app.services.guardrail_audit_service import GuardrailAuditError, GuardrailAuditService
from app.services.guardrail_service import GuardrailService
from app.services.transaction_history_service import TransactionHistoryService
from app.services.transfer_service import TransferService

pytestmark = pytest.mark.unit


class TrackingSession(Session):
    """Real SQLAlchemy session; no engine is needed for empty transactions."""

    def __init__(self):
        super().__init__()
        self.close_calls = 0

    def close(self):
        self.close_calls += 1
        super().close()


@pytest.fixture
def authority():
    user = User(
        id=uuid4(), full_name="Test Customer", email="dispatch@example.com",
        password_hash="test-only-hash", role=UserRole.CUSTOMER.value,
        is_active=True,
    )
    return ToolAuthorization(
        authenticated_user=user, request_id=str(uuid4()),
        conversation_id=uuid4(), conversation_owner_id=user.id,
    )


@pytest.fixture
def persist(monkeypatch):
    mock = Mock(side_effect=lambda record: record.event_id)
    monkeypatch.setattr(GuardrailAuditService, "record_independent", mock)
    return mock


@pytest.fixture
def clock():
    return Mock(return_value=None)


@pytest.fixture
def validator(authority, persist, clock):
    return AuditedToolValidator(
        authorization=authority, check_deadline=clock, guardrails=GuardrailService(),
    )


@pytest.fixture
def dispatcher(validator):
    return dispatch.BankingServiceDispatcher(validator=validator)


@pytest.fixture
def sessions(monkeypatch, persist):
    created = []

    def factory():
        # This is a test of ordering: the real service uses its own independent
        # audit session. No banking session may be opened before audit succeeds.
        assert persist.call_count >= 1
        assert persist.call_args.args[0].evaluation.decision is GuardrailDecision.ALLOW
        db = TrackingSession()
        created.append(db)
        return db

    monkeypatch.setattr(dispatch, "SessionLocal", factory)
    return created


def call(dispatcher, authority, name="get_accounts", payload="{}", **overrides):
    values = {
        "context": authority.context, "tool_name": name,
        "arguments_json": payload,
    }
    values.update(overrides)
    return dispatcher.dispatch(**values)


def assert_code(exc, code=AgentErrorCode.INTERNAL_ERROR):
    assert exc.value.code == code.value


def transfer_json():
    return json.dumps({
        "source_account_id": str(uuid4()), "beneficiary_id": str(uuid4()),
        "amount": "5000.50", "description": "Rent payment",
    })


READ_CASES = [
    ("get_accounts", AccountService, "list_accounts", {}),
    ("get_account_balance", AccountService, "get_balance", {"account_id": str(uuid4())}),
    ("get_beneficiaries", BeneficiaryService, "list_beneficiaries", {}),
    ("get_transaction_history", TransactionHistoryService, "list_transactions",
     {"limit": 10, "offset": 2}),
    ("get_transaction_status", TransactionHistoryService, "get_transaction",
     {"transaction_id": str(uuid4())}),
]


def success_response(name, kwargs):
    if name == "get_accounts":
        return AccountListResponse(accounts=())
    if name == "get_account_balance":
        return AccountBalanceResponse(
            id=kwargs["account_id"], account_number="123456789012",
            account_type=AccountType.SAVINGS, status=AccountStatus.ACTIVE,
            balance=Decimal("100.25"), currency="INR",
        )
    if name == "get_beneficiaries":
        return BeneficiaryListResponse(beneficiaries=())
    if name == "get_transaction_history":
        return TransactionListResponse(
            transactions=(), total=0, limit=kwargs["limit"], offset=kwargs["offset"],
        )
    now = datetime.now(timezone.utc)
    return TransactionResponse(
        id=kwargs["transaction_id"], source_account_id=uuid4(),
        beneficiary_id=uuid4(), amount=Decimal("500.25"), currency="INR",
        status=TransactionStatus.PENDING, description="Private description",
        created_at=now, updated_at=now,
    )


@pytest.mark.parametrize("name,service_type,method,payload", READ_CASES)
def test_real_handler_routes_to_one_service(
    dispatcher, validator, authority, persist, sessions, monkeypatch,
    name, service_type, method, payload,
):
    received = []

    def read(self, **kwargs):
        assert type(self) is service_type
        assert self.db is sessions[0]
        assert self.db.in_transaction() is False
        assert validator.snapshot().active
        persist.assert_called_once()
        received.append(kwargs)
        # Emulate existing service-owned transaction without SQL or a DB.
        with self.db.begin():
            return success_response(name, kwargs)

    monkeypatch.setattr(service_type, method, read)
    with call(dispatcher, authority, name, json.dumps(payload)) as pending:
        definition = get_tool_definition(AgentToolName(name))
        assert type(pending) is dispatch.DispatchedToolCall
        assert type(pending.result) is definition.success_model
        assert pending.result.request_id == authority.context.request_id
        assert pending.result.tool_name is AgentToolName(name)
        expected = {"user_id": authority.context.user_id}
        for key, value in payload.items():
            expected[key] = (
                getattr(pending.admitted_call.validated_call.arguments, key)
                if key.endswith("_id") else value
            )
        assert received == [expected]
        assert len(sessions) == 1
        assert sessions[0].close_calls == 1
        assert not sessions[0].in_transaction()
        assert validator.snapshot().active
        assert "123456789012" not in pending.result.model_dump_json()
        assert "Private description" not in pending.result.model_dump_json()
    assert not validator.snapshot().active


def test_fresh_session_per_attempt(dispatcher, authority, sessions, monkeypatch):
    monkeypatch.setattr(AccountService, "list_accounts",
                        lambda self, **kwargs: AccountListResponse(accounts=()))
    for _ in range(2):
        with call(dispatcher, authority):
            pass
    assert len(sessions) == 2
    assert sessions[0] is not sessions[1]
    assert all(db.close_calls == 1 for db in sessions)


@pytest.mark.parametrize("name,payload,code", [
    ("execute_transfer", "{}", AgentErrorCode.ACCESS_DENIED),
    ("get_accounts", '{"user_id":"foreign"}', AgentErrorCode.INVALID_LLM_RESPONSE),
    ("get_accounts", "{", AgentErrorCode.INVALID_LLM_RESPONSE),
    ("initiate_transfer", transfer_json(), AgentErrorCode.ACCESS_DENIED),
])
def test_rejected_proposals_never_open_banking_session(
    dispatcher, authority, sessions, persist, name, payload, code,
):
    with pytest.raises(AgentException) as exc:
        with call(dispatcher, authority, name, payload):
            pytest.fail("Rejected proposal dispatched.")
    assert_code(exc, code)
    assert sessions == []
    assert persist.call_args.args[0].evaluation.decision is GuardrailDecision.BLOCK


def test_transfer_handler_and_service_never_called(
    dispatcher, authority, sessions, persist, monkeypatch,
):
    constructor = Mock(side_effect=AssertionError("Transfer service called."))
    monkeypatch.setattr(TransferService, "__init__", constructor)
    with pytest.raises(AgentException) as exc:
        with call(dispatcher, authority, "initiate_transfer", transfer_json()):
            pytest.fail("Mutation dispatched.")
    assert_code(exc, AgentErrorCode.ACCESS_DENIED)
    constructor.assert_not_called()
    assert sessions == []
    assert persist.call_count == 2
    assert persist.call_args_list[0].args[0].evaluation.decision is GuardrailDecision.ALLOW
    record = persist.call_args_list[1].args[0]
    assert record.evaluation.decision is GuardrailDecision.BLOCK
    assert record.evaluation.checks[0].reason_code is GuardrailReasonCode.UNAUTHORIZED_ACCESS


def test_audit_failure_prevents_banking_session(dispatcher, authority, sessions, persist):
    persist.side_effect = GuardrailAuditError("PRIVATE_AUDIT_FAILURE")
    with pytest.raises(AgentException) as exc:
        with call(dispatcher, authority):
            pytest.fail("Unaudited call dispatched.")
    assert_code(exc, AgentErrorCode.GUARDRAIL_UNAVAILABLE)
    assert sessions == []


def test_foreign_context_prevents_banking_session(dispatcher, authority, sessions):
    with pytest.raises(AgentException) as exc:
        with call(dispatcher, authority, context=replace(authority.context)):
            pytest.fail("Foreign context dispatched.")
    assert_code(exc, AgentErrorCode.ACCESS_DENIED)
    assert sessions == []


def test_exhausted_budget_prevents_extra_session(
    dispatcher, authority, sessions, monkeypatch,
):
    monkeypatch.setattr(AccountService, "list_accounts",
                        lambda self, **kwargs: AccountListResponse(accounts=()))
    for _ in range(5):
        with call(dispatcher, authority):
            pass
    with pytest.raises(AgentException) as exc:
        with call(dispatcher, authority):
            pytest.fail("Exhausted budget dispatched.")
    assert_code(exc, AgentErrorCode.RATE_LIMIT_EXCEEDED)
    assert len(sessions) == 5


def test_pending_result_scope_rejects_overlap(
    dispatcher, authority, sessions, validator, monkeypatch,
):
    monkeypatch.setattr(AccountService, "list_accounts",
                        lambda self, **kwargs: AccountListResponse(accounts=()))
    with call(dispatcher, authority):
        assert sessions[0].close_calls == 1
        with pytest.raises(AgentException) as exc:
            with call(dispatcher, authority):
                pytest.fail("Overlapping call dispatched.")
        assert_code(exc, AgentErrorCode.CONVERSATION_BUSY)
        assert validator.snapshot().active
    assert len(sessions) == 1


@pytest.mark.parametrize("checks,expected_sessions", [(2, 0), (3, 1)])
def test_deadline_rechecked_before_dispatch(
    dispatcher, authority, clock, sessions, monkeypatch, checks, expected_sessions,
):
    service_call = Mock()
    monkeypatch.setattr(AccountService, "list_accounts", service_call)
    clock.side_effect = [None] * checks + [AgentException(AgentErrorCode.TIMEOUT)]
    with pytest.raises(AgentException) as exc:
        with call(dispatcher, authority):
            pytest.fail("Expired call dispatched.")
    assert_code(exc, AgentErrorCode.TIMEOUT)
    service_call.assert_not_called()
    assert len(sessions) == expected_sessions
    assert all(db.close_calls == 1 for db in sessions)


def test_dirty_session_rejected_and_rolled_back(
    dispatcher, authority, monkeypatch, persist,
):
    db = TrackingSession()
    db.begin()
    monkeypatch.setattr(dispatch, "SessionLocal", lambda: db)
    constructor = Mock()
    monkeypatch.setattr(AccountService, "__init__", constructor)
    with pytest.raises(AgentException) as exc:
        with call(dispatcher, authority):
            pytest.fail("Active transaction accepted.")
    assert_code(exc)
    constructor.assert_not_called()
    assert db.close_calls == 1
    assert not db.in_transaction()
    assert persist.call_count == 2
    assert persist.call_args.args[0].evaluation.decision is GuardrailDecision.BLOCK


def test_constructor_opening_transaction_rejected(
    dispatcher, authority, sessions, monkeypatch,
):
    def constructor(self, db):
        self.db = db
        db.begin()
    monkeypatch.setattr(AccountService, "__init__", constructor)
    service_call = Mock()
    monkeypatch.setattr(AccountService, "list_accounts", service_call)
    with pytest.raises(AgentException) as exc:
        with call(dispatcher, authority):
            pytest.fail("Service constructor transaction accepted.")
    assert_code(exc)
    service_call.assert_not_called()
    assert sessions[0].close_calls == 1
    assert not sessions[0].in_transaction()


def test_session_creation_error_is_safe(dispatcher, authority, persist, monkeypatch):
    monkeypatch.setattr(dispatch, "SessionLocal", Mock(side_effect=RuntimeError("PRIVATE_DSN")))
    with pytest.raises(AgentException) as exc:
        with call(dispatcher, authority):
            pytest.fail("Invalid session dispatched.")
    assert_code(exc)
    assert "PRIVATE_DSN" not in str(exc.value)
    assert persist.call_count == 2


def test_constructor_exception_closes_session(dispatcher, authority, sessions, monkeypatch):
    monkeypatch.setattr(AccountService, "__init__", Mock(side_effect=RuntimeError("PRIVATE_CONSTRUCTOR")))
    with pytest.raises(AgentException) as exc:
        with call(dispatcher, authority):
            pytest.fail("Constructor failure released a result.")
    assert_code(exc)
    assert "PRIVATE_CONSTRUCTOR" not in str(exc.value)
    assert sessions[0].close_calls == 1


def test_handler_failure_preserves_typed_failure(dispatcher, authority, sessions, monkeypatch):
    failure = Mock(side_effect=NotFoundException("PRIVATE_ACCOUNT"))
    monkeypatch.setattr(AccountService, "get_balance", failure)
    payload = json.dumps({"account_id": str(uuid4())})
    with call(dispatcher, authority, "get_account_balance", payload) as pending:
        assert type(pending.result) is ToolFailure
        assert pending.result.error_code is ToolErrorCode.NOT_FOUND
        assert "PRIVATE_ACCOUNT" not in pending.result.model_dump_json()
        assert sessions[0].close_calls == 1
    failure.assert_called_once()


def test_unclosed_transaction_prevents_result_release(dispatcher, authority, sessions, monkeypatch):
    def read(self, **kwargs):
        self.db.begin()
        return AccountListResponse(accounts=())
    monkeypatch.setattr(AccountService, "list_accounts", read)
    with pytest.raises(AgentException) as exc:
        with call(dispatcher, authority):
            pytest.fail("Result with open transaction released.")
    assert_code(exc)
    assert sessions[0].close_calls == 1
    assert not sessions[0].in_transaction()

def test_session_close_failure_prevents_release(dispatcher, authority, monkeypatch):
    class BrokenCloseSession(TrackingSession):
        def close(self):
            super().close()
            raise RuntimeError("PRIVATE_CLOSE_FAILURE")
    db = BrokenCloseSession()
    monkeypatch.setattr(dispatch, "SessionLocal", lambda: db)
    monkeypatch.setattr(AccountService, "list_accounts",
                        lambda self, **kwargs: AccountListResponse(accounts=()))
    with pytest.raises(AgentException) as exc:
        with call(dispatcher, authority):
            pytest.fail("Result released after failed session cleanup.")
    assert_code(exc)
    assert "PRIVATE_CLOSE_FAILURE" not in str(exc.value)
    assert db.close_calls == 1

def test_downstream_error_releases_scope_without_reopening_session(
    dispatcher, authority, sessions, validator, persist, monkeypatch,
):
    monkeypatch.setattr(AccountService, "list_accounts",
                        lambda self, **kwargs: AccountListResponse(accounts=()))
    with pytest.raises(RuntimeError, match="downstream"):
        with call(dispatcher, authority):
            raise RuntimeError("downstream")
    assert sessions[0].close_calls == 1
    assert len(sessions) == 1
    assert not validator.snapshot().active
    persist.assert_called_once()

@pytest.mark.parametrize("value", [None, {}, Mock()])
def test_invalid_validator_rejected(value):
    with pytest.raises(AgentException) as exc:
        dispatch.BankingServiceDispatcher(validator=value)
    assert_code(exc, AgentErrorCode.GUARDRAIL_UNAVAILABLE)

@pytest.mark.parametrize("malformed", [None, {}, "untrusted result"])
def test_invalid_handler_result_is_not_released(
    dispatcher, authority, sessions, persist, monkeypatch, malformed,
):
    name = AgentToolName.GET_ACCOUNTS
    handler = Mock(return_value=malformed)
    entries = dict(registry._BANKING_TOOL_REGISTRY)
    entries[name] = replace(entries[name], handler=handler)
    monkeypatch.setattr(registry, "_BANKING_TOOL_REGISTRY", MappingProxyType(entries))
    with pytest.raises(AgentException) as exc:
        with call(dispatcher, authority):
            pytest.fail("Malformed handler result released.")
    assert_code(exc)
    handler.assert_called_once()
    assert sessions[0].close_calls == 1
    persist.assert_called_once()

def test_unexpected_handler_exception_closes_session_without_retry(
    dispatcher, authority, sessions, persist, monkeypatch, caplog,
):
    name = AgentToolName.GET_ACCOUNTS
    handler = Mock(side_effect=RuntimeError("PRIVATE_HANDLER_ERROR"))
    entries = dict(registry._BANKING_TOOL_REGISTRY)
    entries[name] = replace(entries[name], handler=handler)
    monkeypatch.setattr(registry, "_BANKING_TOOL_REGISTRY", MappingProxyType(entries))
    with pytest.raises(AgentException) as exc:
        with call(dispatcher, authority):
            pytest.fail("Unexpected handler failure released a result.")
    assert_code(exc)
    handler.assert_called_once()
    assert sessions[0].close_calls == 1
    assert "PRIVATE_HANDLER_ERROR" not in str(exc.value)
    assert "PRIVATE_HANDLER_ERROR" not in caplog.text
    persist.assert_called_once()
