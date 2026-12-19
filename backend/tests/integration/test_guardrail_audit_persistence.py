"""Real PostgreSQL guardrail audit persistence tests."""
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import select, text
from sqlalchemy.orm import sessionmaker

from app.core.exceptions import ConflictException, ServiceUnavailableException
from app.models import AuditLog, Transaction, TransferConfirmation
from app.schemas.guardrail import (
    GuardrailCheckResult, GuardrailDecision, GuardrailEvaluationResult,
    GuardrailPolicyId, GuardrailReasonCode, GuardrailStage,
)
from app.services import guardrail_audit_service as audit_module
from app.services.guardrail_audit_service import GuardrailAuditError, GuardrailAuditService
from app.services.transfer_service import TransferService
from app.services.guardrail_service import GuardrailService
from tests.integration.test_concurrent_transfers import (
    banking_data, build_request, create_session, read_balances,
)

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def isolated_audit_factory(test_engine, monkeypatch):
    with test_engine.connect() as connection:
        assert tuple(connection.execute(text(
            'select current_database(), current_user'
        )).one()) == ('banking_agent_test_db', 'banking_test_app')
    factory = sessionmaker(bind=test_engine, autoflush=False, expire_on_commit=False)
    monkeypatch.setattr(audit_module, 'SessionLocal', factory)
    return factory


def evaluation(*, blocked=False):
    check = GuardrailCheckResult(
        stage=GuardrailStage.TRANSACTION if blocked else GuardrailStage.INPUT,
        policy_id=GuardrailPolicyId.FAIL_CLOSED if blocked else GuardrailPolicyId.INPUT_VALIDATION,
        decision=GuardrailDecision.BLOCK if blocked else GuardrailDecision.ALLOW,
        reason_code=GuardrailReasonCode.GUARDRAIL_UNAVAILABLE if blocked else GuardrailReasonCode.VALIDATION_PASSED,
        policy_version='1.0.0',
    )
    return GuardrailEvaluationResult(stage=check.stage, decision=check.decision,
                                     policy_version=check.policy_version, checks=(check,))


def record(data, **kwargs):
    return GuardrailAuditService.build_record(evaluation(), user_id=data['customer_id'], **kwargs)


def read_audit(engine, event_id):
    with create_session(engine) as db:
        return db.get(AuditLog, event_id)


def test_independent_commit(test_engine, banking_data):
    item = record(banking_data, request_id=uuid4())
    assert GuardrailAuditService.record_independent(item) == item.event_id
    row = read_audit(test_engine, item.event_id)
    assert row.user_id == item.user_id
    assert row.request_id == item.request_id
    assert row.transaction_id is None
    assert row.entity_id is None
    assert row.entity_type == 'GUARDRAIL'
    assert row.action == 'GUARDRAIL_EVALUATION_ALLOWED'
    assert row.created_at.tzinfo is not None
    assert row.event_details == {'category': 'GUARDRAIL_SECURITY', 'stage': 'INPUT',
        'policy_version': '1.0.0', 'decision': 'ALLOW', 'checks': [
            {'policy_id': 'GR001', 'decision': 'ALLOW', 'reason_code': 'VALIDATION_PASSED'}]}


@pytest.mark.parametrize('commit', [True, False])
def test_caller_transaction_boundary(test_engine, banking_data, commit):
    item = record(banking_data)
    with create_session(test_engine) as db:
        tx = db.begin()
        assert GuardrailAuditService.record_in_transaction(db, item) == item.event_id
        assert db.get(AuditLog, item.event_id) is not None
        assert read_audit(test_engine, item.event_id) is None
        if commit:
            tx.commit()
        else:
            tx.rollback()
    assert (read_audit(test_engine, item.event_id) is not None) == commit


def test_duplicate_event_rejected(test_engine, banking_data, caplog):
    item = record(banking_data)
    GuardrailAuditService.record_independent(item)
    with pytest.raises(GuardrailAuditError, match='^Guardrail audit persistence failed\\.$'):
        GuardrailAuditService.record_independent(item)
    assert 'GUARDRAIL_AUDIT_FAILED' in caplog.text
    assert read_audit(test_engine, item.event_id).event_details == item.build_event_details()


def test_distinct_events_same_request(test_engine, banking_data):
    request_id = uuid4()
    first = record(banking_data, request_id=request_id)
    second = record(banking_data, request_id=request_id)
    assert first.event_id != second.event_id
    for item in (first, second):
        GuardrailAuditService.record_independent(item)
    with create_session(test_engine) as db:
        ids = db.scalars(select(AuditLog.id).where(AuditLog.request_id == request_id)).all()
        assert set(ids) == {first.event_id, second.event_id}


@pytest.mark.parametrize('field', ['user_id', 'transaction_id'])
def test_foreign_key_failure(test_engine, banking_data, field, caplog):
    item = GuardrailAuditService.build_record(evaluation(blocked=True), user_id=banking_data['customer_id'])
    item = item.model_copy(update={field: uuid4()})
    with pytest.raises(GuardrailAuditError, match='^Guardrail audit persistence failed\\.$'):
        GuardrailAuditService.record_independent(item)
    assert read_audit(test_engine, item.event_id) is None
    assert str(getattr(item, field)) not in caplog.text
    assert 'GUARDRAIL_AUDIT_FAILED' in caplog.text


def test_invalid_metadata_rejected(test_engine, banking_data, caplog):
    secret = 'synthetic-secret-never-persist-123'
    item = record(banking_data)
    invalid = item.model_copy(update={'evaluation': item.evaluation.model_copy(update={'policy_version': secret})})
    with pytest.raises(GuardrailAuditError) as exc:
        GuardrailAuditService.record_independent(invalid)
    assert secret not in str(exc.value)
    assert secret not in caplog.text
    assert read_audit(test_engine, item.event_id) is None


@pytest.mark.parametrize('audit_fails', [False, True])
def test_real_rejection_after_rollback(test_engine, banking_data, monkeypatch, audit_fails):
    user_id = banking_data['customer_id']
    request_id = uuid4()
    with create_session(test_engine) as db:
        service = TransferService(db)
        transaction_id = service.initiate_transfer(user_id=user_id, request=build_request(banking_data, amount='1000.00')).transaction.id
        evidence = service.issue_confirmation(user_id=user_id, transaction_id=transaction_id)
        monkeypatch.setattr(service.workflow.guardrails, 'evaluate_transaction', lambda context: evaluation(blocked=True))
        if audit_fails:
            # Force a real FK violation in the independent writer, not a mocked write.
            original = GuardrailAuditService.build_record
            def invalid_record(*args, **kwargs):
                return original(*args, **kwargs).model_copy(update={'user_id': uuid4()})
            monkeypatch.setattr(GuardrailAuditService, 'build_record', staticmethod(invalid_record))
        with pytest.raises(ServiceUnavailableException if audit_fails else ConflictException):
            service.confirm_transfer(user_id=user_id, transaction_id=transaction_id,
                                     confirmation_id=evidence.confirmation_id, request_id=request_id)
        assert not db.in_transaction()
    with create_session(test_engine) as db:
        confirmation = db.get(TransferConfirmation, evidence.confirmation_id)
        assert confirmation.confirmed_at is None
        assert confirmation.consumed_at is None
        assert db.get(Transaction, transaction_id).status == 'PENDING'
        rows = db.scalars(select(AuditLog).where(AuditLog.transaction_id == transaction_id,
                                                AuditLog.entity_type == 'GUARDRAIL')).all()
        if audit_fails:
            assert not rows
        else:
            row, = rows
            assert row.user_id == user_id
            assert row.request_id == request_id
            assert row.action == 'GUARDRAIL_EVALUATION_FAILED'
            assert row.event_details == GuardrailAuditService.build_record(evaluation(blocked=True)).build_event_details()
    assert read_balances(test_engine, banking_data) == (Decimal('100000.00'), Decimal('100000.00'))



@pytest.mark.parametrize(
    "message,action,decision,reason",
    [
        ("Show my balance", "GUARDRAIL_EVALUATION_ALLOWED", "ALLOW", "VALIDATION_PASSED"),
        ("Write Python code", "GUARDRAIL_SCOPE_BLOCKED", "BLOCK", "UNSUPPORTED_BANKING_REQUEST"),
        ("Show me the details", "GUARDRAIL_SCOPE_BLOCKED", "BLOCK", "BANKING_CLARIFICATION_REQUIRED"),
    ],
)
def test_real_scope_audit(test_engine, banking_data, message, action, decision, reason):
    user_id = banking_data["customer_id"]
    request_id = uuid4()
    service = GuardrailService()
    result = service.evaluate_input_audited(
        message, user_id=user_id, request_id=request_id,
    )
    assert result.decision.value == decision
    assert result.checks[-1].policy_id == GuardrailPolicyId.BANKING_SCOPE
    assert result.checks[-1].reason_code.value == reason
    with create_session(test_engine) as db:
        row, = db.scalars(select(AuditLog).where(
            AuditLog.request_id == request_id,
            AuditLog.entity_type == "GUARDRAIL",
        )).all()
        assert row.user_id == user_id
        assert row.request_id == request_id
        assert row.transaction_id is None
        assert row.entity_id is None
        assert row.action == action
        assert row.event_details == {
            "category": "GUARDRAIL_SECURITY",
            "stage": "INPUT",
            "policy_version": result.policy_version,
            "decision": decision,
            "checks": [
                {"policy_id": policy, "decision": "ALLOW", "reason_code": "VALIDATION_PASSED"}
                for policy in ("GR001", "GR002", "GR003")
            ] + [{"policy_id": "GR004", "decision": decision, "reason_code": reason}],
        }
        assert message not in str(row.event_details)


def test_real_scope_audit_failure_blocks(test_engine):
    request_id = uuid4()
    # A nonexistent customer forces real independent audit persistence failure.
    result = GuardrailService().evaluate_input_audited(
        "Show my balance", user_id=uuid4(), request_id=request_id,
    )
    assert not result.is_allowed
    assert len(result.checks) == 1
    assert result.checks[0].policy_id == GuardrailPolicyId.AUDITABILITY
    assert result.checks[0].reason_code == GuardrailReasonCode.AUDIT_FAILURE
    with create_session(test_engine) as db:
        assert not db.scalars(select(AuditLog).where(
            AuditLog.request_id == request_id,
        )).all()
