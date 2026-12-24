
from datetime import datetime, timezone
from unittest.mock import MagicMock
from uuid import UUID, uuid4

import pytest
from sqlalchemy.orm import Session

from app.core.exceptions import (
    BadRequestException,
    ConflictException,
    NotFoundException,
)
from app.models.conversation import Conversation
from app.repositories.conversation_repository import (
    ConversationRepository,
)
from app.services.conversation_service import (
    ConversationService,
)
from app.schemas.agent_conversation import ConversationStatus


@pytest.fixture
def db():
    return MagicMock(spec=Session)


@pytest.fixture
def service(db):
    service = ConversationService(db)
    service.conversations = MagicMock(
        spec=ConversationRepository
    )
    return service


@pytest.fixture
def user_id():
    return uuid4()


@pytest.fixture
def conversation(user_id):
    now = datetime.now(timezone.utc)

    return Conversation(
        id=uuid4(),
        user_id=user_id,
        status="ACTIVE",
        created_at=now,
        updated_at=now,
        last_sequence=0,
        claim_generation=0,
    )


def test_create_conversation(
    service, db, user_id, conversation
):
    service.conversations.create.return_value = conversation

    result = service.create_conversation(user_id)

    assert result.conversation_id == conversation.id
    assert result.status == ConversationStatus.ACTIVE

    service.conversations.create.assert_called_once_with(
        user_id=user_id
    )
    db.begin.assert_called_once_with()


def test_get_conversation(
    service, user_id, conversation
):
    service.conversations.get_by_id_and_user_id.return_value = (
        conversation
    )

    result = service.get_conversation(
        user_id, conversation.id
    )

    assert result.conversation_id == conversation.id

    service.conversations.get_by_id_and_user_id.assert_called_once_with(
        conversation_id=conversation.id,
        user_id=user_id,
    )


def test_get_missing_conversation(service, user_id):
    service.conversations.get_by_id_and_user_id.return_value = None

    with pytest.raises(NotFoundException):
        service.get_conversation(user_id, uuid4())


def test_list_conversations(
    service, user_id, conversation
):
    service.conversations.list_page_by_user_id.return_value = (
        [conversation], True
    )

    result = service.list_conversations(
        user_id, limit=1, offset=0
    )

    assert len(result.items) == 1
    assert result.has_more is True
    assert result.limit == 1
    assert result.offset == 0

    service.conversations.list_page_by_user_id.assert_called_once_with(
        user_id, limit=1, offset=0
    )


def test_empty_conversation_list(service, user_id):
    service.conversations.list_page_by_user_id.return_value = (
        [], False
    )

    result = service.list_conversations(user_id)

    assert result.items == ()
    assert result.has_more is False


def test_close_conversation(
    service, user_id, conversation
):
    conversation.status = "CLOSED"
    service.conversations.close.return_value = conversation

    result = service.close_conversation(
        user_id, conversation.id
    )

    assert result.status == ConversationStatus.CLOSED

    service.conversations.close.assert_called_once_with(
        conversation_id=conversation.id,
        user_id=user_id,
    )


def test_close_missing_conversation(service, user_id):
    service.conversations.close.return_value = None

    with pytest.raises(NotFoundException):
        service.close_conversation(user_id, uuid4())


def test_close_busy_conversation(service, user_id):
    service.conversations.close.side_effect = ValueError(
        "Conversation has an active request."
    )

    with pytest.raises(ConflictException) as exc:
        service.close_conversation(user_id, uuid4())

    assert exc.value.status_code == 409
    assert exc.value.code == "CONVERSATION_CONFLICT"


def test_delete_conversation(service, user_id):
    conversation_id = uuid4()
    service.conversations.delete.return_value = True

    assert service.delete_conversation(
        user_id, conversation_id
    ) is None

    service.conversations.delete.assert_called_once_with(
        conversation_id=conversation_id,
        user_id=user_id,
    )


def test_delete_missing_conversation(service, user_id):
    service.conversations.delete.return_value = False

    with pytest.raises(NotFoundException):
        service.delete_conversation(user_id, uuid4())


def test_delete_busy_conversation(service, user_id):
    service.conversations.delete.side_effect = ValueError(
        "Conversation has an active request."
    )

    with pytest.raises(ConflictException):
        service.delete_conversation(user_id, uuid4())


@pytest.mark.parametrize(
    "invalid_id",
    [None, "", "invalid", 123, True, UUID(int=0)],
)
@pytest.mark.parametrize(
    "method",
    [
        "create_conversation",
        "get_conversation",
        "list_conversations",
        "close_conversation",
        "delete_conversation",
    ],
)
def test_invalid_user_id(
    service, db, invalid_id, method
):
    operation = getattr(service, method)

    args = (
        (invalid_id,)
        if method in (
            "create_conversation",
            "list_conversations",
        )
        else (invalid_id, uuid4())
    )

    with pytest.raises(BadRequestException):
        operation(*args)

    db.begin.assert_not_called()


@pytest.mark.parametrize(
    "invalid_id",
    [None, "", "invalid", 123, True, UUID(int=0)],
)
@pytest.mark.parametrize(
    "method",
    [
        "get_conversation",
        "close_conversation",
        "delete_conversation",
    ],
)
def test_invalid_conversation_id(
    service, db, user_id, invalid_id, method
):
    with pytest.raises(BadRequestException):
        getattr(service, method)(user_id, invalid_id)

    db.begin.assert_not_called()


@pytest.mark.parametrize(
    "limit", [0, -1, 101, True, "20", None, 1.5]
)
def test_invalid_limit(service, db, user_id, limit):
    with pytest.raises(BadRequestException):
        service.list_conversations(user_id, limit=limit)

    db.begin.assert_not_called()


@pytest.mark.parametrize(
    "offset", [-1, 10001, True, "0", None, 1.5]
)
def test_invalid_offset(service, db, user_id, offset):
    with pytest.raises(BadRequestException):
        service.list_conversations(user_id, offset=offset)

    db.begin.assert_not_called()


def test_database_failure_propagates(
    service, db, user_id
):
    service.conversations.create.side_effect = RuntimeError(
        "Database failure"
    )

    with pytest.raises(RuntimeError):
        service.create_conversation(user_id)

    transaction = db.begin.return_value

    assert (
        transaction.__exit__.call_args.args[0]
        is RuntimeError
    )


def test_response_excludes_internal_fields(
    service, user_id, conversation
):
    service.conversations.create.return_value = conversation

    result = service.create_conversation(user_id)

    assert set(result.model_dump()) == {
        "conversation_id",
        "status",
        "created_at",
        "updated_at",
    }
