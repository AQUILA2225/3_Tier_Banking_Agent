from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock
from uuid import uuid4

import pytest
from sqlalchemy.dialects import postgresql

from app.services.conversation_retention import (
    ConversationRetentionError,
    ConversationRetentionService,
)


@pytest.fixture
def setup():
    db = MagicMock()

    service = ConversationRetentionService(db)
    service.conversations = Mock()
    service.conversations.delete.return_value = True

    db.scalars.return_value.all.return_value = []

    return service, db


def make_conversation(
    *,
    age_days=31,
    status="ACTIVE",
    active_request_id=None,
    claim_expires_at=None,
):
    return SimpleNamespace(
        id=uuid4(),
        user_id=uuid4(),
        status=status,
        updated_at=(
            datetime.now(timezone.utc)
            - timedelta(days=age_days)
        ),
        active_request_id=active_request_id,
        claim_expires_at=claim_expires_at,
    )


def set_candidates(db, *conversations):
    db.scalars.return_value.all.return_value = list(
        conversations
    )


def test_default_retention_period(setup):
    service, _ = setup

    assert service.retention_days == 30


def test_custom_retention_period():
    service = ConversationRetentionService(
        MagicMock(),
        retention_days=15,
    )

    assert service.retention_days == 15


@pytest.mark.parametrize(
    "value",
    [None, True, "30", 0, -1, 31],
)
def test_invalid_retention_period(value):
    with pytest.raises(ConversationRetentionError):
        ConversationRetentionService(
            MagicMock(),
            retention_days=value,
        )


@pytest.mark.parametrize(
    "value",
    [None, True, "100", 0, -1, 101],
)
def test_invalid_batch_size(setup, value):
    service, db = setup

    with pytest.raises(ConversationRetentionError):
        service.cleanup_expired(batch_size=value)

    db.begin.assert_not_called()


def test_empty_cleanup(setup):
    service, _ = setup

    assert service.cleanup_expired() == 0
    service.conversations.delete.assert_not_called()


def test_delete_expired_active_conversation(setup):
    service, db = setup

    conversation = make_conversation()
    set_candidates(db, conversation)

    assert service.cleanup_expired() == 1

    service.conversations.delete.assert_called_once_with(
        conversation_id=conversation.id,
        user_id=conversation.user_id,
    )


def test_delete_expired_closed_conversation(setup):
    service, db = setup

    conversation = make_conversation(status="CLOSED")
    set_candidates(db, conversation)

    assert service.cleanup_expired() == 1


def test_preserve_recent_conversation(setup):
    service, db = setup

    conversation = make_conversation(age_days=10)
    set_candidates(db, conversation)

    assert service.cleanup_expired() == 0
    service.conversations.delete.assert_not_called()


def test_preserve_active_claim(setup):
    service, db = setup

    conversation = make_conversation(
        active_request_id=uuid4(),
        claim_expires_at=(
            datetime.now(timezone.utc)
            + timedelta(minutes=5)
        ),
    )

    set_candidates(db, conversation)

    assert service.cleanup_expired() == 0
    service.conversations.delete.assert_not_called()


def test_preserve_expired_claim(setup):
    service, db = setup

    conversation = make_conversation(
        active_request_id=uuid4(),
        claim_expires_at=(
            datetime.now(timezone.utc)
            - timedelta(minutes=5)
        ),
    )

    set_candidates(db, conversation)

    assert service.cleanup_expired() == 0
    service.conversations.delete.assert_not_called()


@pytest.mark.parametrize(
    "request_present,expiry_present",
    [(True, False), (False, True)],
)
def test_preserve_inconsistent_claim(
    setup,
    request_present,
    expiry_present,
):
    service, db = setup

    conversation = make_conversation(
        active_request_id=(
            uuid4() if request_present else None
        ),
        claim_expires_at=(
            datetime.now(timezone.utc)
            if expiry_present else None
        ),
    )

    set_candidates(db, conversation)

    assert service.cleanup_expired() == 0
    service.conversations.delete.assert_not_called()


def test_invalid_status_preserved(setup):
    service, db = setup

    set_candidates(
        db,
        make_conversation(status="UNKNOWN"),
    )

    assert service.cleanup_expired() == 0


def test_retention_boundary(setup):
    service, _ = setup

    cutoff = datetime.now(timezone.utc)
    conversation = make_conversation()

    conversation.updated_at = cutoff

    assert service._is_eligible(
        conversation,
        cutoff,
    ) is True

    conversation.updated_at = (
        cutoff + timedelta(microseconds=1)
    )

    assert service._is_eligible(
        conversation,
        cutoff,
    ) is False


def test_mixed_cleanup_batch(setup):
    service, db = setup

    expired = make_conversation()
    recent = make_conversation(age_days=1)

    closed = make_conversation(status="CLOSED")

    claimed = make_conversation(
        active_request_id=uuid4(),
        claim_expires_at=datetime.now(timezone.utc),
    )

    set_candidates(
        db,
        expired,
        recent,
        closed,
        claimed,
    )

    assert service.cleanup_expired() == 2
    assert service.conversations.delete.call_count == 2

    deleted_ids = {
        call.kwargs["conversation_id"]
        for call in service.conversations.delete.call_args_list
    }

    assert deleted_ids == {expired.id, closed.id}


def test_cleanup_statement(setup):
    service, _ = setup

    cutoff = datetime.now(timezone.utc)

    statement = service._build_cleanup_statement(
        cutoff,
        25,
    )

    compiled = statement.compile(
        dialect=postgresql.dialect(),
        compile_kwargs={"literal_binds": True},
    )

    sql = str(compiled)

    assert "conversations.updated_at <=" in sql
    assert "conversations.active_request_id IS NULL" in sql
    assert "conversations.claim_expires_at IS NULL" in sql
    assert "conversations.status IN" in sql
    assert "ORDER BY conversations.updated_at ASC" in sql
    assert "conversations.id ASC" in sql
    assert "LIMIT 25" in sql
    assert "FOR UPDATE SKIP LOCKED" in sql


def test_cleanup_uses_transaction(setup):
    service, db = setup

    set_candidates(db, make_conversation())

    service.cleanup_expired()

    db.begin.assert_called_once()

    db.begin.return_value.__enter__.assert_called_once()

    db.begin.return_value.__exit__.assert_called_once_with(
        None,
        None,
        None,
    )


def test_batch_limit_enforced(setup):
    service, db = setup

    set_candidates(
        db,
        make_conversation(),
        make_conversation(),
    )

    with pytest.raises(ConversationRetentionError):
        service.cleanup_expired(batch_size=1)

    service.conversations.delete.assert_not_called()


def test_missing_delete_result_fails(setup):
    service, db = setup

    set_candidates(db, make_conversation())
    service.conversations.delete.return_value = False

    with pytest.raises(ConversationRetentionError):
        service.cleanup_expired()


def test_database_query_failure(setup):
    service, db = setup

    db.scalars.side_effect = RuntimeError(
        "Sensitive database details"
    )

    with pytest.raises(
        ConversationRetentionError,
        match="Conversation cleanup failed.",
    ):
        service.cleanup_expired()

    service.conversations.delete.assert_not_called()


def test_partial_batch_failure(setup):
    service, db = setup

    set_candidates(
        db,
        make_conversation(),
        make_conversation(),
    )

    service.conversations.delete.side_effect = [
        True,
        RuntimeError("Delete failed"),
    ]

    with pytest.raises(ConversationRetentionError):
        service.cleanup_expired()

    assert (
        db.begin.return_value.__exit__.call_args.args[0]
        is not None
    )


def test_commit_failure(setup):
    service, db = setup

    set_candidates(db, make_conversation())

    db.begin.return_value.__exit__.side_effect = (
        RuntimeError("Commit failed")
    )

    with pytest.raises(ConversationRetentionError):
        service.cleanup_expired()