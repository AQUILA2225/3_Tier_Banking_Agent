from uuid import uuid4

import pytest

from app.core.exceptions import (
    ConflictException,
    NotFoundException,
)
from app.models.user import User, UserRole
from app.repositories.conversation_message_repository import (
    ConversationMessageRepository,
)
from app.services.conversation_authorization import (
    ConversationAuthorization,
)
from app.services.conversation_service import ConversationService


pytestmark = pytest.mark.integration


@pytest.fixture
def customers(db_session):
    with db_session.begin():
        first = User(
            full_name="First Customer",
            email=f"{uuid4()}@example.com",
            password_hash="test-password-hash",
            role=UserRole.CUSTOMER.value,
            is_active=True,
        )

        second = User(
            full_name="Second Customer",
            email=f"{uuid4()}@example.com",
            password_hash="test-password-hash",
            role=UserRole.CUSTOMER.value,
            is_active=True,
        )

        db_session.add_all([first, second])
        db_session.flush()

        first_id = first.id
        second_id = second.id

    return first_id, second_id


@pytest.fixture
def owned_conversation(db_session, customers):
    owner_id, other_id = customers

    service = ConversationService(db_session)

    response = service.create_conversation(
        user_id=owner_id,
    )

    return owner_id, other_id, response.conversation_id


def test_owner_access(db_session, owned_conversation):
    owner_id, _, conversation_id = owned_conversation
    authorization = ConversationAuthorization(db_session)

    with db_session.begin():
        conversation = authorization.require_owner(
            user_id=owner_id,
            conversation_id=conversation_id,
        )

        assert conversation.id == conversation_id
        assert conversation.user_id == owner_id


def test_active_owner_access(db_session, owned_conversation):
    owner_id, _, conversation_id = owned_conversation
    authorization = ConversationAuthorization(db_session)

    with db_session.begin():
        conversation = authorization.require_active_owner(
            user_id=owner_id,
            conversation_id=conversation_id,
            for_update=True,
        )

        assert conversation.status == "ACTIVE"


@pytest.mark.parametrize(
    "method",
    ["require_owner", "require_active_owner"],
)
@pytest.mark.parametrize("for_update", [True, False])
def test_cross_customer_access(
    db_session,
    owned_conversation,
    method,
    for_update,
):
    _, other_id, conversation_id = owned_conversation
    authorization = ConversationAuthorization(db_session)

    with pytest.raises(NotFoundException):
        with db_session.begin():
            getattr(authorization, method)(
                user_id=other_id,
                conversation_id=conversation_id,
                for_update=for_update,
            )


def test_missing_conversation(db_session, customers):
    owner_id, _ = customers
    authorization = ConversationAuthorization(db_session)

    with pytest.raises(NotFoundException):
        with db_session.begin():
            authorization.require_owner(
                user_id=owner_id,
                conversation_id=uuid4(),
            )


def test_closed_conversation_owner_access(
    db_session,
    owned_conversation,
):
    owner_id, _, conversation_id = owned_conversation

    ConversationService(db_session).close_conversation(
        user_id=owner_id,
        conversation_id=conversation_id,
    )

    authorization = ConversationAuthorization(db_session)

    with db_session.begin():
        conversation = authorization.require_owner(
            user_id=owner_id,
            conversation_id=conversation_id,
        )

        assert conversation.status == "CLOSED"


def test_closed_conversation_rejects_active_access(
    db_session,
    owned_conversation,
):
    owner_id, _, conversation_id = owned_conversation

    ConversationService(db_session).close_conversation(
        user_id=owner_id,
        conversation_id=conversation_id,
    )

    authorization = ConversationAuthorization(db_session)

    with pytest.raises(ConflictException):
        with db_session.begin():
            authorization.require_active_owner(
                user_id=owner_id,
                conversation_id=conversation_id,
            )


def test_foreign_closed_conversation(
    db_session,
    owned_conversation,
):
    owner_id, other_id, conversation_id = owned_conversation

    ConversationService(db_session).close_conversation(
        user_id=owner_id,
        conversation_id=conversation_id,
    )

    authorization = ConversationAuthorization(db_session)

    with pytest.raises(NotFoundException):
        with db_session.begin():
            authorization.require_active_owner(
                user_id=other_id,
                conversation_id=conversation_id,
            )


def test_deleted_conversation(
    db_session,
    owned_conversation,
):
    owner_id, _, conversation_id = owned_conversation

    ConversationService(db_session).delete_conversation(
        user_id=owner_id,
        conversation_id=conversation_id,
    )

    authorization = ConversationAuthorization(db_session)

    with pytest.raises(NotFoundException):
        with db_session.begin():
            authorization.require_owner(
                user_id=owner_id,
                conversation_id=conversation_id,
            )


def test_unauthorized_message_queries(
    db_session,
    owned_conversation,
):
    _, other_id, conversation_id = owned_conversation
    repository = ConversationMessageRepository(db_session)

    with db_session.begin():
        assert repository.list_by_conversation_id(
            conversation_id,
            other_id,
        ) == []

        assert repository.list_page_by_conversation_id(
            conversation_id,
            other_id,
        ) == ([], False)

        assert repository.list_recent_by_conversation_id(
            conversation_id,
            other_id,
        ) == []

        assert repository.list_by_request_id(
            conversation_id,
            other_id,
            uuid4(),
        ) == []

        assert repository.count_by_conversation_id(
            conversation_id,
            other_id,
        ) == 0
