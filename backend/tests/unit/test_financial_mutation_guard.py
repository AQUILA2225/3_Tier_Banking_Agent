from concurrent.futures import ThreadPoolExecutor
from dataclasses import FrozenInstanceError, replace
from datetime import datetime, timezone
from decimal import Decimal
import json
from unittest.mock import Mock
from uuid import UUID, uuid4

import pytest
from sqlalchemy.orm import Session

import app.agents.tools.banking_service_dispatch as dispatch
from app.agents.tools.audited_tool_validation import AuditedToolValidator
from app.agents.tools.financial_mutation_guard import TrustedTransferOperation
from app.agents.tools.tool_authorization import ToolAuthorization
from app.core.exceptions import ConflictException
from app.models import TransactionStatus, User, UserRole
from app.schemas.account import AccountListResponse
from app.schemas.agent_error import AgentErrorCode, AgentException
from app.schemas.agent_tool import InitiateTransferArguments
from app.schemas.agent_tool_result import InitiateTransferSuccess, ToolFailure
from app.schemas.guardrail import GuardrailDecision
from app.schemas.transaction import TransactionResponse
from app.services.account_service import AccountService
from app.services.guardrail_audit_service import GuardrailAuditError, GuardrailAuditService
from app.services.guardrail_service import GuardrailService
from app.services.transfer_idempotency_service import IdempotencyResult
from app.services.transfer_service import TransferService

pytestmark = pytest.mark.unit


@pytest.fixture
def authority():
    user = User(
        id=uuid4(), full_name="Mutation Customer", email="mutation@example.com",
        password_hash="test-only-hash", role=UserRole.CUSTOMER.value,
        is_active=True,
    )
    return ToolAuthorization(
        authenticated_user=user, request_id=str(uuid4()),
        conversation_id=uuid4(), conversation_owner_id=user.id,
    )


@pytest.fixture
def intent():
    return InitiateTransferArguments(
        source_account_id=str(uuid4()), beneficiary_id=str(uuid4()),
        amount="500.25", description="Rent payment",
    )


@pytest.fixture
def operation(authority, intent):
    return TrustedTransferOperation(
        context=authority.context, operation_id=uuid4(), arguments=intent,
    )


def error_code(exc, code=AgentErrorCode.ACCESS_DENIED):
    assert exc.value.code == code.value


def test_stable_key_and_separate_operations(authority, intent, operation):
    context = authority.context
    same = TrustedTransferOperation(
        context=replace(context, request_id=uuid4()),
        operation_id=operation.operation_id, arguments=intent,
    )
    other = TrustedTransferOperation(
        context=context, operation_id=uuid4(), arguments=intent,
    )
    other_customer = TrustedTransferOperation(
        context=replace(context, user_id=uuid4()),
        operation_id=operation.operation_id, arguments=intent,
    )
    conflicting = TrustedTransferOperation(
        context=context, operation_id=operation.operation_id,
        arguments=intent.model_copy(update={"amount": Decimal("600.25")}),
    )
    assert type(operation.idempotency_key) is UUID
    assert operation.idempotency_key.int != 0
    assert same.idempotency_key == operation.idempotency_key
    assert conflicting.idempotency_key == operation.idempotency_key
    assert other.idempotency_key != operation.idempotency_key
    assert other_customer.idempotency_key != operation.idempotency_key


@pytest.mark.parametrize("bad_id", [None, "operation", 123, True, UUID(int=0)])
def test_invalid_operation_identity(authority, intent, bad_id):
    with pytest.raises(AgentException) as exc:
        TrustedTransferOperation(context=authority.context, operation_id=bad_id, arguments=intent)
    error_code(exc)


@pytest.mark.parametrize("field,value", [
    ("source_account_id", UUID(int=0)),
    ("beneficiary_id", "invalid"),
    ("amount", Decimal("NaN")),
    ("amount", Decimal("Infinity")),
    ("amount", Decimal("0")),
    ("amount", Decimal("1.001")),
    ("amount", True),
    ("amount", Decimal("10000000000000000")),
    ("description", " "),
    ("description", "bad\ntext"),
    ("description", 123),
    ("description", "x" * 256),
    ("idempotency_key", uuid4()),
    ("confirmed", True),
])
def test_forged_intent_cannot_be_bound(authority, intent, field, value):
    with pytest.raises(AgentException) as exc:
        TrustedTransferOperation(
            context=authority.context, operation_id=uuid4(),
            arguments=intent.model_copy(update={field: value}),
        )
    error_code(exc)


@pytest.mark.parametrize("field", ["source_account_id", "beneficiary_id", "amount", "description"])
def test_conflicting_payload_rejected(authority, intent, operation, field):
    update = {
        "source_account_id": uuid4(), "beneficiary_id": uuid4(),
        "amount": Decimal("1.25"), "description": "Different payment",
    }
    with pytest.raises(AgentException) as exc:
        operation.begin_dispatch(
            context=authority.context, arguments=intent.model_copy(update={field: update[field]}),
        )
    error_code(exc)
    assert not operation.requires_reconciliation


@pytest.mark.parametrize("kind", ["copy", "user", "request", "conversation"])
def test_context_substitution_denied(authority, intent, operation, kind):
    context = authority.context
    other = replace(context) if kind == "copy" else replace(
        context, **{f"{kind}_id": uuid4()},
    )
    with pytest.raises(AgentException) as exc:
        operation.validate(context=other, arguments=intent)
    error_code(exc)
    assert not operation.requires_reconciliation


def test_intent_snapshot_and_one_shot(authority, intent, operation):
    original = intent.model_copy()
    # Even internal accidental changes to the source Pydantic instance
    # must not silently change what the trusted operation authorizes.
    object.__setattr__(intent, "amount", Decimal("1000.25"))
    with pytest.raises(AgentException):
        operation.validate(context=authority.context, arguments=intent)
    operation.validate(context=authority.context, arguments=original)
    assert not operation.requires_reconciliation
    assert operation.begin_dispatch(
        context=authority.context, arguments=original,
    ) == operation.idempotency_key
    assert operation.requires_reconciliation
    with pytest.raises(AgentException):
        operation.begin_dispatch(context=authority.context, arguments=original)
    with pytest.raises(FrozenInstanceError):
        operation.operation_id = uuid4()
    assert "Rent payment" not in repr(operation)
    assert str(operation.idempotency_key) not in repr(operation)


def test_atomic_one_shot(authority, intent, operation):
    def attempt():
        try:
            return operation.begin_dispatch(context=authority.context, arguments=intent)
        except AgentException:
            return None
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(lambda _: attempt(), range(16)))
    assert results.count(operation.idempotency_key) == 1
    assert results.count(None) == 15
    assert operation.requires_reconciliation


class TrackingSession(Session):
    def __init__(self):
        super().__init__()
        self.close_calls = 0

    def close(self):
        self.close_calls += 1
        super().close()


@pytest.fixture
def infra(monkeypatch, authority, operation):
    persist = Mock(side_effect=lambda record: record.event_id)
    monkeypatch.setattr(GuardrailAuditService, "record_independent", persist)
    clock = Mock(return_value=None)
    validator = AuditedToolValidator(
        authorization=authority, check_deadline=clock, guardrails=GuardrailService(),
    )
    dispatcher = dispatch.BankingServiceDispatcher(
        validator=validator, mutation_operation=operation,
    )
    sessions = []

    def factory():
        assert persist.call_args.args[0].evaluation.decision is GuardrailDecision.ALLOW
        db = TrackingSession()
        sessions.append(db)
        return db

    monkeypatch.setattr(dispatch, "SessionLocal", factory)
    return dispatcher, validator, persist, clock, sessions


def transfer_call(infra, authority, intent, *, payload=None):
    return infra[0].dispatch(
        context=authority.context, tool_name="initiate_transfer",
        arguments_json=intent.model_dump_json() if payload is None else payload,
    )


@pytest.fixture
def service_call(monkeypatch, infra, operation):
    received = []

    def initiate(self, *, user_id, request, request_id):
        assert operation.requires_reconciliation
        assert self.db is infra[4][-1]
        assert self.db.in_transaction() is False
        assert infra[1].snapshot().active
        received.append((user_id, request, request_id))
        now = datetime.now(timezone.utc)
        with self.db.begin():
            return IdempotencyResult(
                transaction=TransactionResponse(
                    id=uuid4(), source_account_id=request.source_account_id,
                    beneficiary_id=request.beneficiary_id, amount=request.amount,
                    currency="INR", status=TransactionStatus.PENDING,
                    description=request.description, created_at=now, updated_at=now,
                ),
                created=True,
            )

    monkeypatch.setattr(TransferService, "initiate_transfer", initiate)
    return received


def test_real_initiation_handler_and_repeated_call_blocked(
    infra, authority, intent, operation, service_call,
):
    with transfer_call(infra, authority, intent) as pending:
        assert type(pending.result) is InitiateTransferSuccess
        assert pending.mutation_operation is operation
        assert pending.result.request_id == authority.context.request_id
        assert operation.requires_reconciliation
        assert infra[4][0].close_calls == 1
        assert len(service_call) == 1
        user_id, request, request_id = service_call[0]
        assert user_id == authority.context.user_id
        assert request_id == authority.context.request_id
        assert request.idempotency_key == operation.idempotency_key
        assert request.source_account_id == intent.source_account_id
        assert request.beneficiary_id == intent.beneficiary_id
        assert request.amount == intent.amount
        assert request.description == intent.description
        assert str(operation.idempotency_key) not in pending.result.model_dump_json()
        assert str(operation.idempotency_key) not in repr(pending)
    with pytest.raises(AgentException) as exc:
        with transfer_call(infra, authority, intent):
            pytest.fail("Duplicate operation dispatched")
    error_code(exc)
    assert len(service_call) == len(infra[4]) == 1
    assert infra[2].call_args.args[0].evaluation.decision is GuardrailDecision.BLOCK


@pytest.mark.parametrize("field,value", [
    ("amount", "1000.25"), ("source_account_id", str(uuid4())),
    ("beneficiary_id", str(uuid4())), ("description", "Different payment"),
])
def test_intent_mismatch_audited_before_session(
    infra, authority, intent, operation, service_call, field, value,
):
    data = json.loads(intent.model_dump_json())
    data[field] = value
    with pytest.raises(AgentException) as exc:
        with transfer_call(infra, authority, intent, payload=json.dumps(data)):
            pytest.fail("Conflicting intent dispatched")
    error_code(exc)
    assert not service_call and not infra[4]
    assert not operation.requires_reconciliation
    assert infra[2].call_args.args[0].evaluation.decision is GuardrailDecision.BLOCK


@pytest.mark.parametrize("field,value", [
    ("operation_id", str(uuid4())), ("idempotency_key", str(uuid4())),
    ("confirmed", True), ("human_review_approved", True), ("risk_score", 0),
])
def test_model_controlled_mutation_metadata_rejected(
    infra, authority, intent, operation, service_call, field, value,
):
    data = json.loads(intent.model_dump_json())
    data[field] = value
    with pytest.raises(AgentException) as exc:
        with transfer_call(infra, authority, intent, payload=json.dumps(data)):
            pytest.fail("Protected field accepted")
    error_code(exc, AgentErrorCode.INVALID_LLM_RESPONSE)
    assert not service_call and not infra[4]
    assert not operation.requires_reconciliation


def test_audit_failure_does_not_start_operation(
    infra, authority, intent, operation, service_call,
):
    infra[2].side_effect = GuardrailAuditError("PRIVATE_AUDIT_FAILURE")
    with pytest.raises(AgentException) as exc:
        with transfer_call(infra, authority, intent):
            pytest.fail("Unaudited transfer dispatched")
    error_code(exc, AgentErrorCode.GUARDRAIL_UNAVAILABLE)
    assert not infra[4] and not service_call
    assert not operation.requires_reconciliation


@pytest.mark.parametrize("checks,session_count", [(2, 0), (3, 1)])
def test_pre_dispatch_timeout_does_not_start_operation(
    infra, authority, intent, operation, service_call, checks, session_count,
):
    infra[3].side_effect = [None] * checks + [AgentException(AgentErrorCode.TIMEOUT)]
    with pytest.raises(AgentException) as exc:
        with transfer_call(infra, authority, intent):
            pytest.fail("Expired operation dispatched")
    error_code(exc, AgentErrorCode.TIMEOUT)
    assert not service_call and not operation.requires_reconciliation
    assert len(infra[4]) == session_count
    assert all(db.close_calls == 1 for db in infra[4])


def test_post_dispatch_timeout_keeps_reconciliation(
    infra, authority, intent, operation, service_call,
):
    infra[3].side_effect = [None] * 4 + [AgentException(AgentErrorCode.TIMEOUT)]
    with pytest.raises(AgentException) as exc:
        with transfer_call(infra, authority, intent):
            pytest.fail("Late mutation result released")
    error_code(exc, AgentErrorCode.TIMEOUT)
    assert len(service_call) == 1
    assert operation.requires_reconciliation
    assert infra[4][0].close_calls == 1


@pytest.mark.parametrize("failure", [RuntimeError("PRIVATE_FAILURE"), ConflictException("PRIVATE_CONFLICT")])
def test_service_failure_preserves_reconciliation_without_retry(
    infra, authority, intent, operation, monkeypatch, failure,
):
    service = Mock(side_effect=failure)
    monkeypatch.setattr(TransferService, "initiate_transfer", service)
    with transfer_call(infra, authority, intent) as pending:
        assert type(pending.result) is ToolFailure
        assert "PRIVATE_" not in pending.result.model_dump_json()
        assert operation.requires_reconciliation
    with pytest.raises(AgentException):
        with transfer_call(infra, authority, intent):
            pytest.fail("Uncertain operation retried")
    service.assert_called_once()
    assert infra[4][0].close_calls == 1


def test_downstream_failure_keeps_reconciliation(
    infra, authority, intent, operation, service_call,
):
    with pytest.raises(RuntimeError, match="evidence"):
        with transfer_call(infra, authority, intent):
            raise RuntimeError("evidence")
    assert operation.requires_reconciliation
    assert not infra[1].snapshot().active
    assert len(service_call) == 1


def test_close_failure_keeps_reconciliation(
    infra, authority, intent, operation, service_call, monkeypatch,
):
    class BrokenClose(TrackingSession):
        def close(self):
            super().close()
            raise RuntimeError("PRIVATE_CLOSE")

    db = BrokenClose()
    def factory():
        infra[4].append(db)
        return db
    monkeypatch.setattr(dispatch, "SessionLocal", factory)
    with pytest.raises(AgentException) as exc:
        with transfer_call(infra, authority, intent):
            pytest.fail("Result released after close failure")
    error_code(exc, AgentErrorCode.INTERNAL_ERROR)
    assert operation.requires_reconciliation
    assert len(service_call) == 1 and db.close_calls == 1
    assert "PRIVATE_CLOSE" not in str(exc.value)


def test_read_does_not_consume_operation(infra, authority, operation, monkeypatch):
    monkeypatch.setattr(AccountService, "list_accounts",
                        lambda self, **kwargs: AccountListResponse(accounts=()))
    with infra[0].dispatch(context=authority.context, tool_name="get_accounts", arguments_json="{}") as pending:
        assert pending.mutation_operation is None
        assert not operation.requires_reconciliation


def test_foreign_operation_rejected_before_session(infra, authority, intent, operation):
    foreign = TrustedTransferOperation(
        context=replace(authority.context), operation_id=operation.operation_id, arguments=intent,
    )
    dispatcher = dispatch.BankingServiceDispatcher(
        validator=infra[1], mutation_operation=foreign,
    )
    with pytest.raises(AgentException) as exc:
        with dispatcher.dispatch(
            context=authority.context, tool_name="initiate_transfer",
            arguments_json=intent.model_dump_json(),
        ):
            pytest.fail("Foreign operation dispatched")
    error_code(exc)
    assert not infra[4] and not foreign.requires_reconciliation


def test_constructor_error_does_not_consume_operation(
    infra, authority, intent, operation, monkeypatch,
):
    constructor = Mock(side_effect=RuntimeError("PRIVATE_CONSTRUCTOR"))
    monkeypatch.setattr(TransferService, "__init__", constructor)
    with pytest.raises(AgentException) as exc:
        with transfer_call(infra, authority, intent):
            pytest.fail("Broken constructor dispatched")
    error_code(exc, AgentErrorCode.INTERNAL_ERROR)
    assert not operation.requires_reconciliation
    assert infra[4][0].close_calls == 1


def test_no_reset_after_malformed_handler_result(
    infra, authority, intent, operation, monkeypatch,
):
    from types import MappingProxyType
    import app.agents.tools.tool_registry as registry
    from app.schemas.agent_tool import AgentToolName

    name = AgentToolName.INITIATE_TRANSFER
    handler = Mock(return_value={"invalid": True})
    entries = dict(registry._BANKING_TOOL_REGISTRY)
    entries[name] = replace(entries[name], handler=handler)
    monkeypatch.setattr(registry, "_BANKING_TOOL_REGISTRY", MappingProxyType(entries))
    with pytest.raises(AgentException) as exc:
        with transfer_call(infra, authority, intent):
            pytest.fail("Malformed result released")
    error_code(exc, AgentErrorCode.INTERNAL_ERROR)
    assert operation.requires_reconciliation
    handler.assert_called_once()
    assert infra[4][0].close_calls == 1


@pytest.mark.parametrize("bad_binding", [{}, "operation", Mock()])
def test_untrusted_binding_type_denied(infra, bad_binding):
    with pytest.raises(AgentException) as exc:
        dispatch.BankingServiceDispatcher(validator=infra[1], mutation_operation=bad_binding)
    error_code(exc)


def test_duplicate_binding_does_not_reopen_session(
    infra, authority, intent, operation, service_call,
):
    with transfer_call(infra, authority, intent):
        pass
    another_dispatcher = dispatch.BankingServiceDispatcher(
        validator=infra[1], mutation_operation=operation,
    )
    with pytest.raises(AgentException):
        with another_dispatcher.dispatch(
            context=authority.context, tool_name="initiate_transfer",
            arguments_json=intent.model_dump_json(),
        ):
            pytest.fail("Consumed binding reused")
    assert len(service_call) == len(infra[4]) == 1
