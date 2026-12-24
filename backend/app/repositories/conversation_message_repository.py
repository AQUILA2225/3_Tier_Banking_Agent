
"""Ownership-scoped persistence for conversation messages.

The caller must authenticate and authorize the customer.
The persistence service controls sequence allocation, claim
verification, content sanitization and transaction boundaries.
"""
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.conversation import Conversation, ConversationStatus
from app.models.conversation_message import ConversationMessage, MessageRole
from app.repositories.conversation_repository import ConversationRepository


MAX_SEQUENCE = 2147483647


def _require_uuid(value: object) -> None:
    if type(value) is not UUID or value.int == 0:
        raise ValueError("Invalid message identifier.")


def _require_page(limit: int, offset: int) -> None:
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError("Invalid message page limit.")
    if type(offset) is not int or not 0 <= offset <= 10000:
        raise ValueError("Invalid message page offset.")


class ConversationMessageRepository:
    """Persist and retrieve owner-scoped conversation messages."""

    def __init__(self, db: Session):
        self.db = db
        self.conversations = ConversationRepository(db)

    def create(
        self,
        *,
        conversation_id: UUID,
        user_id: UUID,
        request_id: UUID,
        role: MessageRole,
        content: str,
        sequence_number: int,
    ) -> ConversationMessage | None:
        """Insert a sanitized message without ending the transaction."""
        _require_uuid(conversation_id)
        _require_uuid(user_id)
        _require_uuid(request_id)

        if not isinstance(role, MessageRole):
            raise ValueError("Invalid message role.")

        if type(content) is not str or not content.strip():
            raise ValueError("Invalid message content.")

        if "\x00" in content:
            raise ValueError("Invalid message content.")

        max_length = 2000 if role is MessageRole.USER else 4000

        if len(content) > max_length:
            raise ValueError("Message content exceeds maximum length.")

        if (
            type(sequence_number) is not int
            or not 1 <= sequence_number <= MAX_SEQUENCE
        ):
            raise ValueError("Invalid message sequence number.")

        conversation = self.conversations.get_by_id_and_user_id(
            conversation_id,
            user_id,
            for_update=True,
        )

        if conversation is None:
            return None

        if conversation.status != ConversationStatus.ACTIVE.value:
            raise ValueError("Conversation is not active.")

        message = ConversationMessage(
            conversation_id=conversation_id,
            request_id=request_id,
            role=role.value,
            content=content,
            sequence_number=sequence_number,
        )

        self.db.add(message)
        self.db.flush()

        return message

    @staticmethod
    def _owned_statement(
        conversation_id: UUID,
        user_id: UUID,
    ):
        _require_uuid(conversation_id)
        _require_uuid(user_id)

        return (
            select(ConversationMessage)
            .join(
                Conversation,
                Conversation.id == ConversationMessage.conversation_id,
            )
            .where(
                ConversationMessage.conversation_id == conversation_id,
                Conversation.user_id == user_id,
            )
            .execution_options(populate_existing=True)
        )

    def list_by_conversation_id(
        self,
        conversation_id: UUID,
        user_id: UUID,
        *,
        limit: int = 20,
        offset: int = 0,
    ) -> list[ConversationMessage]:
        """Return messages in ascending sequence order."""
        _require_page(limit, offset)

        statement = (
            self._owned_statement(conversation_id, user_id)
            .order_by(ConversationMessage.sequence_number.asc())
            .limit(limit)
            .offset(offset)
        )

        return list(self.db.scalars(statement).all())

    def list_page_by_conversation_id(
        self,
        conversation_id: UUID,
        user_id: UUID,
        *,
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[ConversationMessage], bool]:
        """Return a bounded page and has_more indicator."""
        _require_page(limit, offset)

        statement = (
            self._owned_statement(conversation_id, user_id)
            .order_by(ConversationMessage.sequence_number.asc())
            .limit(limit + 1)
            .offset(offset)
        )

        rows = list(self.db.scalars(statement).all())

        return rows[:limit], len(rows) > limit

    def list_recent_by_conversation_id(
        self,
        conversation_id: UUID,
        user_id: UUID,
        *,
        limit: int = 10,
    ) -> list[ConversationMessage]:
        """Return recent messages in chronological sequence order."""
        _require_page(limit, 0)

        statement = (
            self._owned_statement(conversation_id, user_id)
            .order_by(ConversationMessage.sequence_number.desc())
            .limit(limit)
        )

        rows = list(self.db.scalars(statement).all())

        return list(reversed(rows))

    def list_by_request_id(
        self,
        conversation_id: UUID,
        user_id: UUID,
        request_id: UUID,
    ) -> list[ConversationMessage]:
        """Retrieve messages associated with one trusted request."""
        _require_uuid(request_id)

        statement = (
            self._owned_statement(conversation_id, user_id)
            .where(ConversationMessage.request_id == request_id)
            .order_by(ConversationMessage.sequence_number.asc())
        )

        return list(self.db.scalars(statement).all())

    def count_by_conversation_id(
        self,
        conversation_id: UUID,
        user_id: UUID,
    ) -> int:
        """Count messages belonging to the authorized conversation."""
        _require_uuid(conversation_id)
        _require_uuid(user_id)

        statement = (
            select(func.count(ConversationMessage.id))
            .join(
                Conversation,
                Conversation.id == ConversationMessage.conversation_id,
            )
            .where(
                ConversationMessage.conversation_id == conversation_id,
                Conversation.user_id == user_id,
            )
        )

        return int(self.db.scalar(statement) or 0)
