
"""Ownership-scoped conversation lifecycle management."""

from uuid import UUID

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
from app.schemas.agent_conversation import (
    ConversationResponse,
    ConversationListResponse,
)


class ConversationService:
    """Manage conversations using trusted customer identities."""

    def __init__(self, db: Session):
        self.db = db
        self.conversations = ConversationRepository(db)

    @staticmethod
    def _validate_uuid(value: UUID) -> None:
        if type(value) is not UUID or value.int == 0:
            raise BadRequestException(
                "Invalid conversation identifier."
            )

    @staticmethod
    def _validate_page(limit: int, offset: int) -> None:
        if type(limit) is not int or not 1 <= limit <= 100:
            raise BadRequestException("Invalid page limit.")

        if type(offset) is not int or not 0 <= offset <= 10000:
            raise BadRequestException("Invalid page offset.")

    @staticmethod
    def _to_response(
        conversation: Conversation,
    ) -> ConversationResponse:
        return ConversationResponse(
            conversation_id=conversation.id,
            status=conversation.status,
            created_at=conversation.created_at,
            updated_at=conversation.updated_at,
        )

    def _get_owned_conversation(
        self,
        user_id: UUID,
        conversation_id: UUID,
    ) -> Conversation:
        conversation = (
            self.conversations.get_by_id_and_user_id(
                conversation_id=conversation_id,
                user_id=user_id,
            )
        )

        if conversation is None:
            raise NotFoundException(
                "Conversation not found."
            )

        return conversation

    def create_conversation(
        self,
        user_id: UUID,
    ) -> ConversationResponse:
        self._validate_uuid(user_id)

        with self.db.begin():
            conversation = self.conversations.create(
                user_id=user_id,
            )

            response = self._to_response(conversation)

        return response

    def get_conversation(
        self,
        user_id: UUID,
        conversation_id: UUID,
    ) -> ConversationResponse:
        self._validate_uuid(user_id)
        self._validate_uuid(conversation_id)

        with self.db.begin():
            conversation = self._get_owned_conversation(
                user_id=user_id,
                conversation_id=conversation_id,
            )

            response = self._to_response(conversation)

        return response

    def list_conversations(
        self,
        user_id: UUID,
        *,
        limit: int = 20,
        offset: int = 0,
    ) -> ConversationListResponse:
        self._validate_uuid(user_id)
        self._validate_page(limit, offset)

        with self.db.begin():
            conversations, has_more = (
                self.conversations.list_page_by_user_id(
                    user_id,
                    limit=limit,
                    offset=offset,
                )
            )

            response = ConversationListResponse(
                items=tuple(
                    self._to_response(conversation)
                    for conversation in conversations
                ),
                limit=limit,
                offset=offset,
                has_more=has_more,
            )

        return response

    def close_conversation(
        self,
        user_id: UUID,
        conversation_id: UUID,
    ) -> ConversationResponse:
        self._validate_uuid(user_id)
        self._validate_uuid(conversation_id)

        with self.db.begin():
            try:
                conversation = self.conversations.close(
                    conversation_id=conversation_id,
                    user_id=user_id,
                )
            except ValueError:
                raise ConflictException(
                    "Conversation cannot be closed.",
                    code="CONVERSATION_CONFLICT",
                ) from None

            if conversation is None:
                raise NotFoundException(
                    "Conversation not found."
                )

            response = self._to_response(conversation)

        return response

    def delete_conversation(
        self,
        user_id: UUID,
        conversation_id: UUID,
    ) -> None:
        self._validate_uuid(user_id)
        self._validate_uuid(conversation_id)

        with self.db.begin():
            try:
                deleted = self.conversations.delete(
                    conversation_id=conversation_id,
                    user_id=user_id,
                )
            except ValueError:
                raise ConflictException(
                    "Conversation cannot be deleted.",
                    code="CONVERSATION_CONFLICT",
                ) from None

            if not deleted:
                raise NotFoundException(
                    "Conversation not found."
                )
