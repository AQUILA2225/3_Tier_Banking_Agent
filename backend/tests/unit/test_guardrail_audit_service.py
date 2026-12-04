from unittest.mock import MagicMock, Mock, patch
from uuid import uuid4

import pytest

from sqlalchemy.exc import SQLAlchemyError

from app.models import AuditLog

from app.schemas.guardrail_audit import (
    GuardrailAuditEvent,
)

from app.services.guardrail_audit_service import (
    GuardrailAuditError,
    GuardrailAuditService,
)

from tests.unit.test_guardrail_audit_schema import (
    build_evaluation,
)


pytestmark = pytest.mark.unit


@pytest.fixture
def db():

    session = Mock()

    session.in_transaction.return_value = True

    return session


@pytest.fixture
def record():

    return GuardrailAuditService.build_record(
        build_evaluation(),
        user_id=uuid4(),
        request_id=uuid4(),
    )


@pytest.fixture
def session_factory(db):

    with patch(
        "app.services.guardrail_audit_service.SessionLocal"
    ) as factory:

        context = MagicMock()

        context.__enter__.return_value = db
        context.__exit__.return_value = False

        factory.begin.return_value = context

        yield factory, context


def test_build_record():

    evaluation = build_evaluation()

    user_id = uuid4()

    record = GuardrailAuditService.build_record(
        evaluation,
        user_id=user_id,
    )

    assert record.user_id == user_id
    assert record.evaluation == evaluation

    assert record.event == (
        GuardrailAuditEvent.EVALUATION_ALLOWED
    )


def test_record_in_transaction(db, record):

    event_id = (
        GuardrailAuditService.record_in_transaction(
            db,
            record,
        )
    )

    assert event_id == record.event_id

    db.add.assert_called_once()
    db.flush.assert_called_once()


def test_persisted_audit_fields(db, record):

    GuardrailAuditService.record_in_transaction(
        db,
        record,
    )

    audit = db.add.call_args.args[0]

    assert isinstance(audit, AuditLog)

    assert audit.id == record.event_id
    assert audit.user_id == record.user_id
    assert audit.request_id == record.request_id
    assert audit.transaction_id is None
    assert audit.entity_type == "GUARDRAIL"
    assert audit.entity_id is None

    assert audit.action == (
        GuardrailAuditEvent.EVALUATION_ALLOWED.value
    )

    assert audit.event_details == (
        record.build_event_details()
    )


def test_caller_controls_transaction(db, record):

    GuardrailAuditService.record_in_transaction(
        db,
        record,
    )

    db.commit.assert_not_called()
    db.rollback.assert_not_called()
    db.close.assert_not_called()
    db.begin.assert_not_called()


def test_active_transaction_required(
    db,
    record,
    caplog,
):

    db.in_transaction.return_value = False

    with pytest.raises(GuardrailAuditError):

        GuardrailAuditService.record_in_transaction(
            db,
            record,
        )

    db.add.assert_not_called()
    db.flush.assert_not_called()

    assert "GUARDRAIL_AUDIT_FAILED" in caplog.text


def test_invalid_record_rejected(db):

    with pytest.raises(GuardrailAuditError):

        GuardrailAuditService.record_in_transaction(
            db,
            {"password": "secret"},
        )

    db.add.assert_not_called()


def test_invalid_event_metadata_rejected(
    db,
    record,
):

    invalid = record.model_copy(
        update={
            "event": GuardrailAuditEvent.INPUT_BLOCKED
        }
    )

    with pytest.raises(GuardrailAuditError):

        GuardrailAuditService.record_in_transaction(
            db,
            invalid,
        )

    db.add.assert_not_called()


def test_nested_metadata_revalidated(
    db,
    record,
):

    invalid_check = (
        record.evaluation.checks[0].model_copy(
            update={
                "policy_version": "invalid"
            }
        )
    )

    invalid_evaluation = (
        record.evaluation.model_copy(
            update={
                "checks": (invalid_check,)
            }
        )
    )

    invalid_record = record.model_copy(
        update={
            "evaluation": invalid_evaluation
        }
    )

    with pytest.raises(GuardrailAuditError):

        GuardrailAuditService.record_in_transaction(
            db,
            invalid_record,
        )

    db.add.assert_not_called()


@pytest.mark.parametrize(
    "operation",
    ["add", "flush"],
)
def test_database_failure(
    db,
    record,
    operation,
    caplog,
):

    getattr(db, operation).side_effect = (
        SQLAlchemyError("private-database-error")
    )

    with pytest.raises(GuardrailAuditError) as exc:

        GuardrailAuditService.record_in_transaction(
            db,
            record,
        )

    assert str(exc.value) == (
        "Guardrail audit persistence failed."
    )

    assert "GUARDRAIL_AUDIT_FAILED" in caplog.text

    assert "private-database-error" not in caplog.text

    assert "private-database-error" not in str(
        exc.value
    )

    db.commit.assert_not_called()
    db.rollback.assert_not_called()


def test_independent_persistence(
    db,
    record,
    session_factory,
):

    factory, context = session_factory

    event_id = (
        GuardrailAuditService.record_independent(
            record
        )
    )

    assert event_id == record.event_id

    factory.begin.assert_called_once_with()

    context.__enter__.assert_called_once()

    context.__exit__.assert_called_once_with(
        None,
        None,
        None,
    )

    db.add.assert_called_once()
    db.flush.assert_called_once()


def test_independent_flush_failure(
    db,
    record,
    session_factory,
    caplog,
):

    _, context = session_factory

    db.flush.side_effect = SQLAlchemyError(
        "private-flush-error"
    )

    with pytest.raises(GuardrailAuditError):

        GuardrailAuditService.record_independent(
            record
        )

    context.__exit__.assert_called_once()

    assert context.__exit__.call_args.args[0] is (
        SQLAlchemyError
    )

    assert "GUARDRAIL_AUDIT_FAILED" in caplog.text
    assert "private-flush-error" not in caplog.text


def test_independent_commit_failure(
    record,
    session_factory,
    caplog,
):

    _, context = session_factory

    context.__exit__.side_effect = SQLAlchemyError(
        "private-commit-error"
    )

    with pytest.raises(GuardrailAuditError):

        GuardrailAuditService.record_independent(
            record
        )

    assert "GUARDRAIL_AUDIT_FAILED" in caplog.text

    assert "private-commit-error" not in caplog.text


def test_independent_session_failure(
    record,
    session_factory,
    caplog,
):

    factory, _ = session_factory

    factory.begin.side_effect = SQLAlchemyError(
        "private-connection-error"
    )

    with pytest.raises(GuardrailAuditError):

        GuardrailAuditService.record_independent(
            record
        )

    assert "GUARDRAIL_AUDIT_FAILED" in caplog.text

    assert "private-connection-error" not in caplog.text


def test_same_event_id_preserved(db, record):

    GuardrailAuditService.record_in_transaction(
        db,
        record,
    )

    first = db.add.call_args.args[0]

    GuardrailAuditService.record_in_transaction(
        db,
        record,
    )

    second = db.add.call_args.args[0]

    assert first.id == second.id == record.event_id


def test_unexpected_failure_is_sanitized(
    db,
    record,
    caplog,
):

    db.add.side_effect = RuntimeError(
        "private-internal-error"
    )

    with pytest.raises(GuardrailAuditError) as exc:

        GuardrailAuditService.record_in_transaction(
            db,
            record,
        )

    assert "private-internal-error" not in caplog.text

    assert "private-internal-error" not in str(
        exc.value
    )