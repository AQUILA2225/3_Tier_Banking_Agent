from decimal import Decimal
from unittest.mock import patch
from uuid import uuid4

import pytest
from sqlalchemy import select

from app.core.exceptions import ConflictException, ServiceUnavailableException
from app.models import Account, AuditLog, Transaction, TransactionStatus, TransferConfirmation
from app.schemas.guardrail import (
    GuardrailCheckResult, GuardrailDecision, GuardrailEvaluationResult,
    GuardrailPolicyId, GuardrailReasonCode, GuardrailStage,
)
from app.services.guardrail_audit_service import GuardrailAuditError, GuardrailAuditService
from tests.integration.test_transfer_confirmation_workflow import (
    transfer, prepared_transfer, service, initiate, issue, confirm,
)

pytestmark = pytest.mark.integration


def audits(db, transaction_id):
    return db.scalars(select(AuditLog).where(
        AuditLog.transaction_id == transaction_id,
        AuditLog.entity_type == "GUARDRAIL",
    )).all()


def assert_rolled_back(db, snapshot, transaction_id, confirmation_id):
    with db.begin():
        evidence = db.get(TransferConfirmation, confirmation_id)
        db.refresh(evidence)
        assert evidence.confirmed_at is None
        assert evidence.consumed_at is None
        transaction = db.get(Transaction, transaction_id)
        db.refresh(transaction)
        assert transaction.status == TransactionStatus.PENDING.value
        assert db.get(Account, snapshot.source_account_id).balance == Decimal("100000.00")
        assert db.get(Account, snapshot.destination_account_id).balance == Decimal("10000.00")
        assert not audits(db, transaction_id)


@pytest.mark.parametrize("amount,decision,action,status", [
    ("1000.00", "ALLOW", "GUARDRAIL_EVALUATION_ALLOWED", TransactionStatus.APPROVED),
    ("90000.00", "REQUIRE_HUMAN_REVIEW", "GUARDRAIL_HUMAN_REVIEW_REQUIRED", TransactionStatus.PENDING_REVIEW),
])
def test_successful_audit(db_session, service, prepared_transfer, amount, decision, action, status):
    transaction_id = initiate(service, prepared_transfer, amount=Decimal(amount)).transaction.id
    evidence = issue(service, prepared_transfer, transaction_id)
    request_id = uuid4()
    response = service.confirm_transfer(prepared_transfer.customer_id, transaction_id,
                                        evidence.confirmation_id, request_id=request_id)
    assert response.status == status
    with db_session.begin():
        audit, = audits(db_session, transaction_id)
        assert audit.action == action
        assert audit.user_id == prepared_transfer.customer_id
        assert audit.request_id == request_id
        assert audit.entity_id is None
        assert audit.event_details["decision"] == decision
        assert audit.event_details["stage"] == "TRANSACTION"
        assert set(audit.event_details) == {"category", "stage", "decision", "policy_version", "checks"}
        assert all(set(c) == {"policy_id", "decision", "reason_code"} for c in audit.event_details["checks"])
    with pytest.raises(ConflictException):
        confirm(service, prepared_transfer, transaction_id, evidence.confirmation_id)
    with db_session.begin():
        assert len(audits(db_session, transaction_id)) == 1


@pytest.mark.parametrize("failure", ["audit", "approval"])
def test_atomic_rollback(db_session, service, prepared_transfer, failure):
    transaction_id = initiate(service, prepared_transfer).transaction.id
    evidence = issue(service, prepared_transfer, transaction_id)
    if failure == "audit":
        target = patch.object(GuardrailAuditService, "record_in_transaction", side_effect=GuardrailAuditError("failed"))
        expected = ServiceUnavailableException
    else:
        target = patch.object(service.workflow.transactions, "update_status", side_effect=RuntimeError("failed"))
        expected = RuntimeError
    with target, pytest.raises(expected):
        confirm(service, prepared_transfer, transaction_id, evidence.confirmation_id)
    assert_rolled_back(db_session, prepared_transfer, transaction_id, evidence.confirmation_id)
    assert confirm(service, prepared_transfer, transaction_id, evidence.confirmation_id).status == TransactionStatus.APPROVED


@pytest.mark.parametrize("audit_fails", [False, True])
def test_rejection_audited_after_rollback(db_session, service, prepared_transfer, audit_fails):
    transaction_id = initiate(service, prepared_transfer).transaction.id
    evidence = issue(service, prepared_transfer, transaction_id)
    check = GuardrailCheckResult(policy_id=GuardrailPolicyId.FAIL_CLOSED,
        stage=GuardrailStage.TRANSACTION, decision=GuardrailDecision.BLOCK,
        reason_code=GuardrailReasonCode.GUARDRAIL_UNAVAILABLE, policy_version="1.0.0")
    blocked = GuardrailEvaluationResult(stage=check.stage, decision=check.decision,
        policy_version=check.policy_version, checks=(check,))

    def independent(record):
        # Test the boundary without opening a connection to the development DB.
        assert not db_session.in_transaction()
        assert_rolled_back(db_session, prepared_transfer, transaction_id, evidence.confirmation_id)
        assert record.transaction_id == transaction_id
        assert record.evaluation == blocked
        assert record.event.value == "GUARDRAIL_EVALUATION_FAILED"
        if audit_fails:
            raise GuardrailAuditError("failed")
        return record.event_id

    with patch.object(service.workflow.guardrails, "evaluate_transaction", return_value=blocked), \
        patch.object(GuardrailAuditService, "record_independent", side_effect=independent) as writer:
        with pytest.raises(ServiceUnavailableException if audit_fails else ConflictException):
            confirm(service, prepared_transfer, transaction_id, evidence.confirmation_id)
    writer.assert_called_once()
    assert_rolled_back(db_session, prepared_transfer, transaction_id, evidence.confirmation_id)
