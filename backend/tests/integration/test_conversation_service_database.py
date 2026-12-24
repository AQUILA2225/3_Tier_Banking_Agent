
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from sqlalchemy import select

from app.core.exceptions import (
    ConflictException,
    NotFoundException,
)
from app.models.user import User, UserRole
from app.models.conversation import Conversation
from app.schemas.agent_conversation import ConversationStatus
from app.services.conversation_service import (
    ConversationService,
)


@pytest.fixture
def service(db_session):
    return ConversationService(db_session)


@pytest.fixture
def customers(db_session):
    with db_session.begin():
        users = [
            User(
                full_name=f"Conversation Customer {index}",
                email=f"{uuid4().hex}@example.com",
                password_hash="test-password-hash",
                role=UserRole.CUSTOMER.value,
                is_active=True,
            )
            for index in range(2)
        ]

        db_session.add_all(users)
        db_session.flush()

        ids = tuple(user.id for user in users)

    return ids


def test_create_and_retrieve(service, customers):
    owner, _ = customers

    created = service.create_conversation(owner)

    retrieved = service.get_conversation(
        owner, created.conversation_id
    )

    assert retrieved == created
    assert retrieved.status == ConversationStatus.ACTIVE


def test_conversation_persisted(
    service, customers, db_session
):
    owner, _ = customers

    result = service.create_conversation(owner)

    with db_session.begin():
        row = db_session.get(
            Conversation, result.conversation_id
        )

        assert row is not None
        assert row.user_id == owner
        assert row.last_sequence == 0
        assert row.active_request_id is None


def test_cross_customer_retrieval(service, customers):
    owner, other = customers

    result = service.create_conversation(owner)

    with pytest.raises(NotFoundException):
        service.get_conversation(
            other, result.conversation_id
        )


def test_cross_customer_close(service, customers):
    owner, other = customers

    result = service.create_conversation(owner)

    with pytest.raises(NotFoundException):
        service.close_conversation(
            other, result.conversation_id
        )

    current = service.get_conversation(
        owner, result.conversation_id
    )

    assert current.status == ConversationStatus.ACTIVE


def test_cross_customer_delete(service, customers):
    owner, other = customers

    result = service.create_conversation(owner)

    with pytest.raises(NotFoundException):
        service.delete_conversation(
            other, result.conversation_id
        )

    assert service.get_conversation(
        owner, result.conversation_id
    ) == result


def test_owner_scoped_list(service, customers):
    owner, other = customers

    first = service.create_conversation(owner)
    second = service.create_conversation(owner)
    service.create_conversation(other)

    result = service.list_conversations(owner)

    assert {
        item.conversation_id for item in result.items
    } == {
        first.conversation_id,
        second.conversation_id,
    }


def test_pagination(service, customers):
    owner, _ = customers

    for _ in range(3):
        service.create_conversation(owner)

    first = service.list_conversations(
        owner, limit=2, offset=0
    )

    second = service.list_conversations(
        owner, limit=2, offset=2
    )

    assert len(first.items) == 2
    assert first.has_more is True

    assert len(second.items) == 1
    assert second.has_more is False

    assert not (
        {item.conversation_id for item in first.items}
        & {item.conversation_id for item in second.items}
    )


def test_empty_page(service, customers):
    owner, _ = customers

    result = service.list_conversations(owner)

    assert result.items == ()
    assert result.has_more is False


def test_close_conversation(service, customers):
    owner, _ = customers

    created = service.create_conversation(owner)

    closed = service.close_conversation(
        owner, created.conversation_id
    )

    assert closed.status == ConversationStatus.CLOSED
    assert closed.updated_at == created.updated_at

    retrieved = service.get_conversation(
        owner, created.conversation_id
    )

    assert retrieved.status == ConversationStatus.CLOSED


def test_repeated_close_is_idempotent(service, customers):
    owner, _ = customers

    created = service.create_conversation(owner)

    first = service.close_conversation(
        owner, created.conversation_id
    )

    second = service.close_conversation(
        owner, created.conversation_id
    )

    assert first == second


@pytest.mark.parametrize("close_first", [True, False])
def test_delete_conversation(
    service, customers, close_first
):
    owner, _ = customers

    created = service.create_conversation(owner)

    if close_first:
        service.close_conversation(
            owner, created.conversation_id
        )

    service.delete_conversation(
        owner, created.conversation_id
    )

    with pytest.raises(NotFoundException):
        service.get_conversation(
            owner, created.conversation_id
        )


@pytest.mark.parametrize(
    "method",
    [
        "get_conversation",
        "close_conversation",
        "delete_conversation",
    ],
)
def test_missing_conversation(
    service, customers, method
):
    owner, _ = customers

    with pytest.raises(NotFoundException):
        getattr(service, method)(owner, uuid4())


@pytest.mark.parametrize("expired", [True, False])
@pytest.mark.parametrize(
    "method",
    ["close_conversation", "delete_conversation"],
)
def test_claimed_conversation_is_protected(
    service,
    customers,
    db_session,
    expired,
    method,
):
    owner, _ = customers

    created = service.create_conversation(owner)
    request_id = uuid4()

    expires_at = datetime.now(timezone.utc) + timedelta(
        minutes=-5 if expired else 5
    )

    with db_session.begin():
        row = db_session.get(
            Conversation, created.conversation_id
        )

        row.active_request_id = request_id
        row.claim_expires_at = expires_at
        row.claim_generation = 1

    with pytest.raises(ConflictException):
        getattr(service, method)(
            owner, created.conversation_id
        )

    with db_session.begin():
        row = db_session.get(
            Conversation, created.conversation_id
        )

        assert row is not None
        assert row.status == "ACTIVE"
        assert row.active_request_id == request_id
        assert row.claim_generation == 1


def test_create_rolls_back_on_response_failure(
    service, customers, db_session, monkeypatch
):
    owner, _ = customers

    def fail_response(conversation):
        raise RuntimeError("Response construction failed")

    monkeypatch.setattr(
        service, "_to_response", fail_response
    )

    with pytest.raises(RuntimeError):
        service.create_conversation(owner)

    with db_session.begin():
        rows = db_session.scalars(
            select(Conversation).where(
                Conversation.user_id == owner
            )
        ).all()

        assert rows == []


def test_close_rolls_back_on_response_failure(
    service, customers, db_session, monkeypatch
):
    owner, _ = customers

    created = service.create_conversation(owner)

    def fail_response(conversation):
        raise RuntimeError("Response construction failed")

    monkeypatch.setattr(
        service, "_to_response", fail_response
    )

    with pytest.raises(RuntimeError):
        service.close_conversation(
            owner, created.conversation_id
        )

    with db_session.begin():
        row = db_session.get(
            Conversation, created.conversation_id
        )

        assert row.status == "ACTIVE"
