
"""Unit tests for conversation message repository."""
from unittest.mock import Mock
from uuid import UUID, uuid4

import pytest
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import Session

from app.models.conversation import Conversation
from app.models.conversation_message import ConversationMessage, MessageRole
from app.repositories.conversation_message_repository import (
    ConversationMessageRepository,
)


pytestmark = pytest.mark.unit


@pytest.fixture
def db():
    return Mock(spec=Session)


@pytest.fixture
def repo(db):
    return ConversationMessageRepository(db)


@pytest.fixture
def payload():
    return {
        "conversation_id": uuid4(),
        "user_id": uuid4(),
        "request_id": uuid4(),
        "role": MessageRole.USER,
        "content": "Show my balance",
        "sequence_number": 1,
    }


def no_transaction_end(db):
    db.commit.assert_not_called()
    db.rollback.assert_not_called()
    db.close.assert_not_called()


def compiled(statement):
    query = statement.compile(dialect=postgresql.dialect())
    return str(query), query.params


def test_create_flushes_only(repo, db, payload):
    db.scalar.return_value = Conversation(status="ACTIVE")

    message = repo.create(**payload)

    assert message.conversation_id == payload["conversation_id"]
    assert message.request_id == payload["request_id"]
    assert message.role == "USER"
    assert message.content == payload["content"]
    assert message.sequence_number == 1

    db.add.assert_called_once_with(message)
    db.flush.assert_called_once_with()

    sql, params = compiled(db.scalar.call_args.args[0])

    assert "FOR UPDATE" in sql
    assert "conversations.user_id =" in sql
    assert set(params.values()) == {
        payload["conversation_id"],
        payload["user_id"],
    }

    no_transaction_end(db)


def test_missing_or_foreign_conversation(repo, db, payload):
    db.scalar.return_value = None

    assert repo.create(**payload) is None

    db.add.assert_not_called()
    db.flush.assert_not_called()


@pytest.mark.parametrize("status", ["CLOSED", "FORGED"])
def test_inactive_conversation(repo, db, payload, status):
    db.scalar.return_value = Conversation(status=status)

    with pytest.raises(ValueError):
        repo.create(**payload)

    db.add.assert_not_called()
    db.flush.assert_not_called()


@pytest.mark.parametrize(
    "field",
    ["conversation_id", "user_id", "request_id"],
)
@pytest.mark.parametrize(
    "bad",
    [None, True, 1, "", "invalid", UUID(int=0)],
)
def test_invalid_identifiers(repo, db, payload, field, bad):
    payload[field] = bad

    with pytest.raises(ValueError):
        repo.create(**payload)

    assert not db.mock_calls


@pytest.mark.parametrize(
    "role",
    [None, "USER", "SYSTEM", "TOOL", 1],
)
def test_invalid_roles(repo, db, payload, role):
    payload["role"] = role

    with pytest.raises(ValueError):
        repo.create(**payload)

    assert not db.mock_calls


@pytest.mark.parametrize(
    "content",
    [None, "", "   ", "\n\t", 123, "a\x00b"],
)
def test_invalid_content(repo, db, payload, content):
    payload["content"] = content

    with pytest.raises(ValueError):
        repo.create(**payload)

    assert not db.mock_calls


@pytest.mark.parametrize(
    "role,length",
    [
        (MessageRole.USER, 2001),
        (MessageRole.ASSISTANT, 4001),
    ],
)
def test_content_length_exceeded(repo, db, payload, role, length):
    payload["role"] = role
    payload["content"] = "a" * length

    with pytest.raises(ValueError):
        repo.create(**payload)

    assert not db.mock_calls


@pytest.mark.parametrize(
    "role,length",
    [
        (MessageRole.USER, 2000),
        (MessageRole.ASSISTANT, 4000),
    ],
)
def test_maximum_content_length(repo, db, payload, role, length):
    db.scalar.return_value = Conversation(status="ACTIVE")

    payload["role"] = role
    payload["content"] = "a" * length

    message = repo.create(**payload)

    assert len(message.content) == length


@pytest.mark.parametrize(
    "sequence",
    [0, -1, True, "1", None, 2147483648],
)
def test_invalid_sequence(repo, db, payload, sequence):
    payload["sequence_number"] = sequence

    with pytest.raises(ValueError):
        repo.create(**payload)

    assert not db.mock_calls


@pytest.mark.parametrize(
    "limit,offset",
    [
        (0, 0),
        (101, 0),
        (True, 0),
        ("10", 0),
        (10, -1),
        (10, 10001),
        (10, False),
    ],
)
def test_invalid_pagination(repo, db, limit, offset):
    for method in (
        repo.list_by_conversation_id,
        repo.list_page_by_conversation_id,
    ):
        with pytest.raises(ValueError):
            method(uuid4(), uuid4(), limit=limit, offset=offset)

    assert not db.mock_calls


def test_list_is_owner_scoped_and_ordered(repo, db):
    cid, uid = uuid4(), uuid4()
    db.scalars.return_value.all.return_value = []

    assert repo.list_by_conversation_id(cid, uid) == []

    sql, params = compiled(db.scalars.call_args.args[0])

    assert "conversations.user_id =" in sql
    assert "conversation_messages.conversation_id =" in sql
    assert "conversation_messages.sequence_number ASC" in sql
    assert set(params.values()) == {cid, uid, 20, 0}

    no_transaction_end(db)


def test_page_uses_lookahead(repo, db):
    rows = [
        ConversationMessage(sequence_number=n)
        for n in range(1, 4)
    ]

    db.scalars.return_value.all.return_value = rows

    page, has_more = repo.list_page_by_conversation_id(
        uuid4(), uuid4(), limit=2,
    )

    assert page == rows[:2]
    assert has_more is True


def test_recent_messages_returned_in_ascending_order(repo, db):
    rows = [
        ConversationMessage(sequence_number=n)
        for n in (3, 2, 1)
    ]

    db.scalars.return_value.all.return_value = rows

    result = repo.list_recent_by_conversation_id(
        uuid4(), uuid4(), limit=3,
    )

    assert [row.sequence_number for row in result] == [1, 2, 3]

    sql, _ = compiled(db.scalars.call_args.args[0])

    assert "conversation_messages.sequence_number DESC" in sql
    assert "conversations.user_id =" in sql


def test_request_lookup_is_owner_scoped(repo, db):
    cid, uid, rid = uuid4(), uuid4(), uuid4()

    db.scalars.return_value.all.return_value = []

    assert repo.list_by_request_id(cid, uid, rid) == []

    sql, params = compiled(db.scalars.call_args.args[0])

    assert "conversations.user_id =" in sql
    assert "conversation_messages.request_id =" in sql
    assert set(params.values()) == {cid, uid, rid}


def test_count_is_owner_scoped(repo, db):
    cid, uid = uuid4(), uuid4()
    db.scalar.return_value = 3

    assert repo.count_by_conversation_id(cid, uid) == 3

    sql, params = compiled(db.scalar.call_args.args[0])

    assert "count(conversation_messages.id)" in sql
    assert "conversations.user_id =" in sql
    assert set(params.values()) == {cid, uid}


def test_flush_failure_propagates(repo, db, payload):
    db.scalar.return_value = Conversation(status="ACTIVE")
    db.flush.side_effect = RuntimeError("Synthetic database failure")

    with pytest.raises(RuntimeError):
        repo.create(**payload)

    no_transaction_end(db)
