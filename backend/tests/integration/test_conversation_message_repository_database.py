
"""PostgreSQL integration tests for message persistence."""
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.models import User, UserRole
from app.models.conversation_message import MessageRole
from app.repositories.conversation_repository import ConversationRepository
from app.repositories.conversation_message_repository import (
    ConversationMessageRepository,
)


pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def isolated_database(db_session):
    assert tuple(db_session.execute(text(
        "SELECT current_database(), current_user"
    )).one()) == (
        "banking_agent_test_db",
        "banking_test_app",
    )


@pytest.fixture
def owners(db_session):
    users = [
        User(
            full_name="Message Repository Customer",
            email=f"{uuid4().hex}@example.com",
            password_hash="test-only-password-hash",
            role=UserRole.CUSTOMER.value,
            is_active=True,
        )
        for _ in range(2)
    ]

    db_session.add_all(users)
    db_session.flush()

    return tuple(users)


@pytest.fixture
def conversations(db_session, owners):
    repo = ConversationRepository(db_session)

    return tuple(
        repo.create(user_id=owner.id)
        for owner in owners
    )


@pytest.fixture
def repo(db_session):
    return ConversationMessageRepository(db_session)


def create_message(repo, conversation, **changes):
    payload = {
        "conversation_id": conversation.id,
        "user_id": conversation.user_id,
        "request_id": uuid4(),
        "role": MessageRole.USER,
        "content": "Show my balance",
        "sequence_number": 1,
    }

    payload.update(changes)

    return repo.create(**payload)


def test_create_message(repo, conversations):
    conversation = conversations[0]

    message = create_message(repo, conversation)

    assert message.id.int != 0
    assert message.role == "USER"
    assert message.created_at.tzinfo is not None
    assert message.sequence_number == 1

    assert repo.count_by_conversation_id(
        conversation.id, conversation.user_id,
    ) == 1


def test_cross_customer_access_blocked(repo, conversations):
    first, second = conversations
    message = create_message(repo, first)

    assert create_message(
        repo, first,
        user_id=second.user_id,
        sequence_number=2,
    ) is None

    assert repo.list_by_conversation_id(
        first.id, second.user_id,
    ) == []

    assert repo.list_page_by_conversation_id(
        first.id, second.user_id,
    ) == ([], False)

    assert repo.list_recent_by_conversation_id(
        first.id, second.user_id,
    ) == []

    assert repo.list_by_request_id(
        first.id, second.user_id, message.request_id,
    ) == []

    assert repo.count_by_conversation_id(
        first.id, second.user_id,
    ) == 0


def test_missing_conversation(repo, conversations):
    conversation = conversations[0]

    assert create_message(
        repo, conversation,
        conversation_id=uuid4(),
    ) is None


def test_message_ordering_and_pagination(repo, conversations):
    conversation = conversations[0]

    for sequence in (3, 1, 4, 2):
        create_message(
            repo, conversation,
            sequence_number=sequence,
        )

    cid, uid = conversation.id, conversation.user_id

    rows = repo.list_by_conversation_id(cid, uid)

    assert [row.sequence_number for row in rows] == [1, 2, 3, 4]

    page, has_more = repo.list_page_by_conversation_id(
        cid, uid, limit=2,
    )

    assert [row.sequence_number for row in page] == [1, 2]
    assert has_more is True

    page, has_more = repo.list_page_by_conversation_id(
        cid, uid, limit=2, offset=2,
    )

    assert [row.sequence_number for row in page] == [3, 4]
    assert has_more is False


def test_recent_message_history(repo, conversations):
    conversation = conversations[0]

    for sequence in range(1, 6):
        create_message(
            repo, conversation,
            sequence_number=sequence,
        )

    rows = repo.list_recent_by_conversation_id(
        conversation.id,
        conversation.user_id,
        limit=3,
    )

    assert [row.sequence_number for row in rows] == [3, 4, 5]


def test_request_message_lookup(repo, conversations):
    conversation = conversations[0]
    request_id = uuid4()

    create_message(
        repo, conversation,
        request_id=request_id,
    )

    create_message(
        repo, conversation,
        request_id=request_id,
        role=MessageRole.ASSISTANT,
        content="Your balance is available.",
        sequence_number=2,
    )

    create_message(
        repo, conversation,
        sequence_number=3,
    )

    rows = repo.list_by_request_id(
        conversation.id,
        conversation.user_id,
        request_id,
    )

    assert [row.role for row in rows] == ["USER", "ASSISTANT"]


def test_duplicate_sequence_rejected(repo, conversations, db_session):
    conversation = conversations[0]

    create_message(repo, conversation)

    with pytest.raises(IntegrityError) as error:
        with db_session.begin_nested():
            create_message(repo, conversation)

    assert error.value.orig.sqlstate == "23505"


def test_duplicate_request_role_rejected(
    repo, conversations, db_session,
):
    conversation = conversations[0]
    request_id = uuid4()

    create_message(
        repo, conversation,
        request_id=request_id,
    )

    with pytest.raises(IntegrityError) as error:
        with db_session.begin_nested():
            create_message(
                repo, conversation,
                request_id=request_id,
                sequence_number=2,
            )

    assert error.value.orig.sqlstate == "23505"


def test_closed_conversation_rejects_new_messages(
    repo, conversations, db_session,
):
    conversation = conversations[0]

    create_message(repo, conversation)

    ConversationRepository(db_session).close(
        conversation_id=conversation.id,
        user_id=conversation.user_id,
    )

    with pytest.raises(ValueError, match="not active"):
        create_message(
            repo, conversation,
            sequence_number=2,
        )

    assert repo.count_by_conversation_id(
        conversation.id, conversation.user_id,
    ) == 1


def test_caller_controls_rollback(repo, conversations, db_session):
    conversation = conversations[0]
    cid, uid = conversation.id, conversation.user_id

    with db_session.begin_nested() as transaction:
        create_message(repo, conversation)

        assert repo.count_by_conversation_id(cid, uid) == 1

        transaction.rollback()

    assert repo.count_by_conversation_id(cid, uid) == 0


def test_request_identifier_is_conversation_scoped(
    repo, conversations,
):
    first, second = conversations
    request_id = uuid4()

    create_message(repo, first, request_id=request_id)
    create_message(repo, second, request_id=request_id)

    for conversation in conversations:
        rows = repo.list_by_request_id(
            conversation.id,
            conversation.user_id,
            request_id,
        )

        assert len(rows) == 1
        assert rows[0].conversation_id == conversation.id
