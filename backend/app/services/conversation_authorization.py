"""Conversation ownership and authorization boundary."""

from uuid import UUID

from sqlalchemy.orm import Session

from app.core.exceptions import (
    BadRequestException,
    ConflictException,
    NotFoundException,
)
from app.models.conversation import (
    Conversation,
    ConversationStatus,
)
from app.repositories.conversation_repository import (
    ConversationRepository,
)


class ConversationAuthorization:
    """Verify conversation access using trusted customer identities.

    Authentication and customer permissions must be verified by
    the caller before invoking this component.

    The caller owns the database transaction.
    """

    def __init__(self, db: Session):
        self.conversations = ConversationRepository(db)

    @staticmethod
    def _validate_uuid(value: UUID) -> None:
        if type(value) is not UUID or value.int == 0:
            raise BadRequestException(
                "Invalid conversation identifier."
            )

    def require_owner(
        self,
        *,
        user_id: UUID,
        conversation_id: UUID,
        for_update: bool = False,
    ) -> Conversation:
        """Require ownership without revealing foreign resources."""

        self._validate_uuid(user_id)
        self._validate_uuid(conversation_id)

        if type(for_update) is not bool:
            raise BadRequestException(
                "Invalid authorization option."
            )

        conversation = (
            self.conversations.get_by_id_and_user_id(
                conversation_id=conversation_id,
                user_id=user_id,
                for_update=for_update,
            )
        )

        if (
            conversation is None
            or conversation.user_id != user_id
            or conversation.id != conversation_id
        ):
            raise NotFoundException(
                "Conversation not found."
            )

        return conversation

    def require_active_owner(
        self,
        *,
        user_id: UUID,
        conversation_id: UUID,
        for_update: bool = False,
    ) -> Conversation:
        """Require ownership of an active conversation."""

        conversation = self.require_owner(
            user_id=user_id,
            conversation_id=conversation_id,
            for_update=for_update,
        )

        if conversation.status != ConversationStatus.ACTIVE.value:
            raise ConflictException(
                "Conversation is not active.",
                code="CONVERSATION_CONFLICT",
            )

        return conversation
