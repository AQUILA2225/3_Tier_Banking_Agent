from types import SimpleNamespace
from unittest.mock import MagicMock
from uuid import UUID, uuid4

import pytest
from sqlalchemy.orm import Session

from app.core.exceptions import (
    BadRequestException,
    ConflictException,
    NotFoundException,
)
from app.services.conversation_authorization import (
    ConversationAuthorization,
)


pytestmark = pytest.mark.unit


@pytest.fixture
def authorization():
    db = MagicMock(spec=Session)
    service = ConversationAuthorization(db)
    service.conversations = MagicMock()
    return service


@pytest.fixture
def conversation():
    return SimpleNamespace(
        id=uuid4(),
        user_id=uuid4(),
        status="ACTIVE",
    )


def test_require_owner(authorization, conversation):
    authorization.conversations.get_by_id_and_user_id.return_value = (
        conversation
    )

    result = authorization.require_owner(
        user_id=conversation.user_id,
        conversation_id=conversation.id,
    )

    assert result is conversation

    authorization.conversations.get_by_id_and_user_id.assert_called_once_with(
        conversation_id=conversation.id,
        user_id=conversation.user_id,
        for_update=False,
    )


def test_require_owner_with_lock(authorization, conversation):
    authorization.conversations.get_by_id_and_user_id.return_value = (
        conversation
    )

    authorization.require_owner(
        user_id=conversation.user_id,
        conversation_id=conversation.id,
        for_update=True,
    )

    authorization.conversations.get_by_id_and_user_id.assert_called_once_with(
        conversation_id=conversation.id,
        user_id=conversation.user_id,
        for_update=True,
    )


def test_missing_conversation(authorization):
    authorization.conversations.get_by_id_and_user_id.return_value = None

    with pytest.raises(NotFoundException):
        authorization.require_owner(
            user_id=uuid4(),
            conversation_id=uuid4(),
        )


def test_foreign_conversation(authorization, conversation):
    authorization.conversations.get_by_id_and_user_id.return_value = (
        conversation
    )

    with pytest.raises(NotFoundException):
        authorization.require_owner(
            user_id=uuid4(),
            conversation_id=conversation.id,
        )


def test_mismatched_conversation_id(authorization, conversation):
    authorization.conversations.get_by_id_and_user_id.return_value = (
        conversation
    )

    with pytest.raises(NotFoundException):
        authorization.require_owner(
            user_id=conversation.user_id,
            conversation_id=uuid4(),
        )


def test_closed_conversation_owner(authorization, conversation):
    conversation.status = "CLOSED"

    authorization.conversations.get_by_id_and_user_id.return_value = (
        conversation
    )

    result = authorization.require_owner(
        user_id=conversation.user_id,
        conversation_id=conversation.id,
    )

    assert result is conversation


def test_require_active_owner(authorization, conversation):
    authorization.conversations.get_by_id_and_user_id.return_value = (
        conversation
    )

    result = authorization.require_active_owner(
        user_id=conversation.user_id,
        conversation_id=conversation.id,
    )

    assert result is conversation


def test_require_active_owner_with_lock(
    authorization,
    conversation,
):
    authorization.conversations.get_by_id_and_user_id.return_value = (
        conversation
    )

    authorization.require_active_owner(
        user_id=conversation.user_id,
        conversation_id=conversation.id,
        for_update=True,
    )

    authorization.conversations.get_by_id_and_user_id.assert_called_once_with(
        conversation_id=conversation.id,
        user_id=conversation.user_id,
        for_update=True,
    )


@pytest.mark.parametrize("status", ["CLOSED", "UNKNOWN"])
def test_reject_nonactive_conversation(
    authorization,
    conversation,
    status,
):
    conversation.status = status

    authorization.conversations.get_by_id_and_user_id.return_value = (
        conversation
    )

    with pytest.raises(ConflictException):
        authorization.require_active_owner(
            user_id=conversation.user_id,
            conversation_id=conversation.id,
        )


def test_foreign_closed_conversation_returns_not_found(
    authorization,
    conversation,
):
    conversation.status = "CLOSED"

    authorization.conversations.get_by_id_and_user_id.return_value = (
        conversation
    )

    with pytest.raises(NotFoundException):
        authorization.require_active_owner(
            user_id=uuid4(),
            conversation_id=conversation.id,
        )


@pytest.mark.parametrize(
    "invalid",
    [None, "", "invalid", 123, True, UUID(int=0)],
)
@pytest.mark.parametrize(
    "field",
    ["user_id", "conversation_id"],
)
@pytest.mark.parametrize(
    "method",
    ["require_owner", "require_active_owner"],
)
def test_invalid_identifiers(
    authorization,
    invalid,
    field,
    method,
):
    arguments = {
        "user_id": uuid4(),
        "conversation_id": uuid4(),
    }

    arguments[field] = invalid

    with pytest.raises(BadRequestException):
        getattr(authorization, method)(**arguments)

    authorization.conversations.get_by_id_and_user_id.assert_not_called()


@pytest.mark.parametrize(
    "invalid",
    [None, 0, 1, "true", "false"],
)
def test_invalid_lock_option(authorization, invalid):
    with pytest.raises(BadRequestException):
        authorization.require_owner(
            user_id=uuid4(),
            conversation_id=uuid4(),
            for_update=invalid,
        )

    authorization.conversations.get_by_id_and_user_id.assert_not_called()


def test_database_failure_propagates(authorization):
    authorization.conversations.get_by_id_and_user_id.side_effect = (
        RuntimeError("Database unavailable")
    )

    with pytest.raises(RuntimeError):
        authorization.require_owner(
            user_id=uuid4(),
            conversation_id=uuid4(),
        )
