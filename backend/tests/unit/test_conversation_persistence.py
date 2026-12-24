
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock
from uuid import UUID, uuid4

import pytest

from app.models.conversation_message import MessageRole
from app.services.conversation_persistence import (
    ConversationPersistenceError,
    ConversationPersistenceService,
    PersistenceStatus,
)


@pytest.fixture
def context():

    now = datetime.now(timezone.utc)

    arguments = {
        "user_id": uuid4(),
        "conversation_id": uuid4(),
        "request_id": uuid4(),
        "claim_generation": 1,
        "user_message": "Show my accounts",
        "assistant_message": "Your accounts are available.",
        "input_approved": True,
        "output_approved": True,
    }

    conversation = SimpleNamespace(
        status="ACTIVE",
        last_sequence=0,
        active_request_id=arguments["request_id"],
        claim_generation=1,
        claim_expires_at=now + timedelta(minutes=5),
        updated_at=now,
    )

    db = MagicMock()
    service = ConversationPersistenceService(db)

    service.authorization = MagicMock()
    service.authorization.require_owner.return_value = conversation

    service.messages = MagicMock()
    service.messages.list_by_request_id.return_value = []

    return service, conversation, arguments, db


def existing_pair(arguments):

    return [
        SimpleNamespace(
            role="USER",
            content=arguments["user_message"],
            sequence_number=1,
        ),
        SimpleNamespace(
            role="ASSISTANT",
            content=arguments["assistant_message"],
            sequence_number=2,
        ),
    ]


def test_successful_persistence(context):

    service, conversation, arguments, db = context

    result = service.persist_turn(**arguments)

    assert result is PersistenceStatus.STORED
    assert service.messages.create.call_count == 2
    assert conversation.last_sequence == 2
    assert conversation.active_request_id is None
    assert conversation.claim_expires_at is None
    assert conversation.claim_generation == 1

    calls = service.messages.create.call_args_list

    assert calls[0].kwargs["role"] is MessageRole.USER
    assert calls[1].kwargs["role"] is MessageRole.ASSISTANT
    assert calls[0].kwargs["sequence_number"] == 1
    assert calls[1].kwargs["sequence_number"] == 2

    db.begin.assert_called_once()
    db.flush.assert_called_once()


def test_owner_row_is_locked(context):

    service, _, arguments, _ = context

    service.persist_turn(**arguments)

    service.authorization.require_owner.assert_called_once_with(
        user_id=arguments["user_id"],
        conversation_id=arguments["conversation_id"],
        for_update=True,
    )


def test_sequence_continues(context):

    service, conversation, arguments, _ = context
    conversation.last_sequence = 8

    service.persist_turn(**arguments)

    assert conversation.last_sequence == 10

    calls = service.messages.create.call_args_list

    assert calls[0].kwargs["sequence_number"] == 9
    assert calls[1].kwargs["sequence_number"] == 10


def test_activity_timestamp_updated(context):

    service, conversation, arguments, _ = context

    previous = datetime.now(timezone.utc) - timedelta(days=1)
    conversation.updated_at = previous

    service.persist_turn(**arguments)

    assert conversation.updated_at > previous


def test_duplicate_request_is_idempotent(context):

    service, conversation, arguments, db = context

    conversation.last_sequence = 2
    conversation.active_request_id = uuid4()
    conversation.claim_generation = 2

    newer_claim = conversation.active_request_id
    previous_activity = conversation.updated_at

    service.messages.list_by_request_id.return_value = (
        existing_pair(arguments)
    )

    result = service.persist_turn(**arguments)

    assert result is PersistenceStatus.ALREADY_STORED
    assert conversation.active_request_id == newer_claim
    assert conversation.claim_generation == 2
    assert conversation.updated_at == previous_activity

    service.messages.create.assert_not_called()
    db.flush.assert_not_called()


def test_conflicting_duplicate_rejected(context):

    service, conversation, arguments, _ = context

    conversation.last_sequence = 2

    service.messages.list_by_request_id.return_value = (
        existing_pair(arguments)
    )

    arguments["assistant_message"] = "Different response."

    with pytest.raises(ConversationPersistenceError):
        service.persist_turn(**arguments)

    service.messages.create.assert_not_called()


def test_incomplete_existing_pair_rejected(context):

    service, conversation, arguments, _ = context

    conversation.last_sequence = 1

    service.messages.list_by_request_id.return_value = (
        existing_pair(arguments)[:1]
    )

    with pytest.raises(ConversationPersistenceError):
        service.persist_turn(**arguments)

    service.messages.create.assert_not_called()


@pytest.mark.parametrize(
    "field,value",
    [
        ("input_approved", False),
        ("output_approved", False),
        ("input_approved", 1),
        ("assistant_message", ""),
        ("assistant_message", "Your balance is 5000."),
        ("user_message", "My password is secret123"),
    ],
)
def test_unsafe_turn_not_persisted(context, field, value):

    service, conversation, arguments, db = context

    arguments[field] = value
    previous_activity = conversation.updated_at

    result = service.persist_turn(**arguments)

    assert result is PersistenceStatus.SKIPPED
    assert conversation.last_sequence == 0
    assert conversation.updated_at == previous_activity

    service.messages.create.assert_not_called()
    db.flush.assert_not_called()


@pytest.mark.parametrize(
    "field,value",
    [
        ("user_id", UUID(int=0)),
        ("conversation_id", UUID(int=0)),
        ("request_id", UUID(int=0)),
        ("claim_generation", True),
        ("claim_generation", 0),
        ("claim_generation", -1),
    ],
)
def test_invalid_identifiers(context, field, value):

    service, _, arguments, db = context

    arguments[field] = value

    with pytest.raises(ConversationPersistenceError):
        service.persist_turn(**arguments)

    db.begin.assert_not_called()


@pytest.mark.parametrize(
    "field,value",
    [
        ("active_request_id", uuid4()),
        ("claim_generation", 2),
        ("claim_expires_at", None),
        ("status", "CLOSED"),
        ("last_sequence", 2147483646),
    ],
)
def test_invalid_conversation_state(context, field, value):

    service, conversation, arguments, _ = context

    setattr(conversation, field, value)

    with pytest.raises(ConversationPersistenceError):
        service.persist_turn(**arguments)

    service.messages.create.assert_not_called()


def test_expired_claim_rejected(context):

    service, conversation, arguments, _ = context

    conversation.claim_expires_at = (
        datetime.now(timezone.utc) - timedelta(seconds=1)
    )

    with pytest.raises(ConversationPersistenceError):
        service.persist_turn(**arguments)

    service.messages.create.assert_not_called()


def test_unauthorized_conversation_rejected(context):

    service, _, arguments, _ = context

    service.authorization.require_owner.side_effect = (
        PermissionError("Denied")
    )

    with pytest.raises(ConversationPersistenceError):
        service.persist_turn(**arguments)

    service.messages.list_by_request_id.assert_not_called()
    service.messages.create.assert_not_called()


def test_second_insert_failure(context):

    service, conversation, arguments, db = context

    service.messages.create.side_effect = [
        MagicMock(),
        RuntimeError("Sensitive database error"),
    ]

    with pytest.raises(ConversationPersistenceError) as error:
        service.persist_turn(**arguments)

    assert str(error.value) == "Conversation persistence failed."
    assert conversation.last_sequence == 0
    assert conversation.active_request_id == arguments["request_id"]

    transaction = db.begin.return_value
    assert transaction.__exit__.call_args.args[0] is RuntimeError

    db.flush.assert_not_called()


def test_missing_created_record(context):

    service, conversation, arguments, _ = context

    service.messages.create.return_value = None

    with pytest.raises(ConversationPersistenceError):
        service.persist_turn(**arguments)

    assert conversation.last_sequence == 0


def test_flush_failure_is_safe(context):

    service, _, arguments, db = context

    db.flush.side_effect = RuntimeError("Sensitive data")

    with pytest.raises(
        ConversationPersistenceError,
        match="Conversation persistence failed.",
    ):
        service.persist_turn(**arguments)


def test_commit_failure_is_safe(context):

    service, _, arguments, db = context

    db.begin.return_value.__exit__.side_effect = (
        RuntimeError("Commit failed")
    )

    with pytest.raises(
        ConversationPersistenceError,
        match="Conversation persistence failed.",
    ):
        service.persist_turn(**arguments)
