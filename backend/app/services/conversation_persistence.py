
"""Atomic persistence of validated conversation turns."""

from datetime import datetime, timezone
from enum import Enum
from uuid import UUID

from sqlalchemy.orm import Session

from app.models.conversation import ConversationStatus
from app.models.conversation_message import MessageRole
from app.repositories.conversation_message_repository import (
    ConversationMessageRepository,
)
from app.services.conversation_authorization import (
    ConversationAuthorization,
)
from app.services.conversation_privacy import (
    ConversationPrivacyService,
)
from app.guardrails.config import (
    DEFAULT_GUARDRAIL_CONFIG,
    GuardrailConfig,
)


MAX_SEQUENCE = 2147483647


class PersistenceStatus(str, Enum):
    STORED = "STORED"
    ALREADY_STORED = "ALREADY_STORED"
    SKIPPED = "SKIPPED"


class ConversationPersistenceError(Exception):
    """Safe conversation persistence failure."""


class ConversationPersistenceService:

    def __init__(
        self,
        db: Session,
        *,
        config: GuardrailConfig = DEFAULT_GUARDRAIL_CONFIG,
    ) -> None:

        self.db = db
        self.authorization = ConversationAuthorization(db)
        self.messages = ConversationMessageRepository(db)
        self.privacy = ConversationPrivacyService(config=config)

    @staticmethod
    def _validate_uuid(value: object) -> None:

        if type(value) is not UUID or value.int == 0:
            raise ConversationPersistenceError(
                "Invalid persistence identifier."
            )

    def persist_turn(
        self,
        *,
        user_id: UUID,
        conversation_id: UUID,
        request_id: UUID,
        claim_generation: int,
        user_message: object,
        assistant_message: object,
        input_approved: bool,
        output_approved: bool,
    ) -> PersistenceStatus:

        self._validate_uuid(user_id)
        self._validate_uuid(conversation_id)
        self._validate_uuid(request_id)

        if (
            type(claim_generation) is not int
            or not 1 <= claim_generation <= 9223372036854775807
        ):
            raise ConversationPersistenceError(
                "Invalid claim generation."
            )

        turn = self.privacy.prepare_turn(
            user_message=user_message,
            assistant_message=assistant_message,
            input_approved=input_approved,
            output_approved=output_approved,
        )

        try:
            with self.db.begin():

                conversation = self.authorization.require_owner(
                    user_id=user_id,
                    conversation_id=conversation_id,
                    for_update=True,
                )

                existing = self.messages.list_by_request_id(
                    conversation_id=conversation_id,
                    user_id=user_id,
                    request_id=request_id,
                )

                # An already committed request must not
                # create duplicate messages or release
                # another request's claim.
                if existing:

                    if (
                        turn is not None
                        and len(existing) == 2
                        and existing[0].role == MessageRole.USER.value
                        and existing[1].role == MessageRole.ASSISTANT.value
                        and existing[0].content == turn.user_message
                        and existing[1].content == turn.assistant_message
                        and existing[0].sequence_number + 1
                        == existing[1].sequence_number
                        and existing[1].sequence_number
                        <= conversation.last_sequence
                    ):
                        return PersistenceStatus.ALREADY_STORED

                    raise ConversationPersistenceError(
                        "Conflicting persistence request."
                    )

                if (
                    conversation.status
                    != ConversationStatus.ACTIVE.value
                ):
                    raise ConversationPersistenceError(
                        "Conversation is not active."
                    )

                if (
                    conversation.active_request_id != request_id
                    or conversation.claim_generation != claim_generation
                    or conversation.claim_expires_at is None
                ):
                    raise ConversationPersistenceError(
                        "Invalid or stale conversation claim."
                    )

                now = datetime.now(timezone.utc)

                if conversation.claim_expires_at <= now:
                    raise ConversationPersistenceError(
                        "Conversation claim has expired."
                    )

                # Unsafe or incomplete turns are not persisted.
                # Claim recovery is handled separately.
                if turn is None:
                    return PersistenceStatus.SKIPPED

                last_sequence = conversation.last_sequence

                if (
                    type(last_sequence) is not int
                    or not 0 <= last_sequence <= MAX_SEQUENCE - 2
                ):
                    raise ConversationPersistenceError(
                        "Conversation sequence limit exceeded."
                    )

                for role, content, sequence in (
                    (
                        MessageRole.USER,
                        turn.user_message,
                        last_sequence + 1,
                    ),
                    (
                        MessageRole.ASSISTANT,
                        turn.assistant_message,
                        last_sequence + 2,
                    ),
                ):

                    record = self.messages.create(
                        conversation_id=conversation_id,
                        user_id=user_id,
                        request_id=request_id,
                        role=role,
                        content=content,
                        sequence_number=sequence,
                    )

                    if record is None:
                        raise ConversationPersistenceError(
                            "Unable to persist conversation message."
                        )

                conversation.last_sequence = last_sequence + 2

                conversation.updated_at = max(
                    datetime.now(timezone.utc),
                    conversation.updated_at,
                )

                conversation.active_request_id = None
                conversation.claim_expires_at = None

                self.db.flush()

                return PersistenceStatus.STORED

        except ConversationPersistenceError:
            raise

        except Exception:
            # Never expose database errors containing message data.
            raise ConversationPersistenceError(
                "Conversation persistence failed."
            ) from None
