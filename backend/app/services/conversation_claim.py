"""Internal conversation concurrency and recovery service."""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

from sqlalchemy.orm import Session

from app.repositories.conversation_message_repository import (
    ConversationMessageRepository,
)
from app.services.conversation_authorization import (
    ConversationAuthorization,
)


DEFAULT_CLAIM_TTL_SECONDS = 300
MAX_CLAIM_GENERATION = 9223372036854775807


class ConversationClaimError(Exception):
    """Safe conversation coordination error."""


@dataclass(frozen=True, slots=True)
class ConversationClaim:
    request_id: UUID
    generation: int
    expires_at: datetime


class ConversationClaimService:

    def __init__(
        self,
        db: Session,
        *,
        ttl_seconds: int = DEFAULT_CLAIM_TTL_SECONDS,
    ) -> None:
        if (
            type(ttl_seconds) is not int
            or not 1 <= ttl_seconds <= 3600
        ):
            raise ConversationClaimError("Invalid claim duration.")

        self.db = db
        self.ttl_seconds = ttl_seconds
        self.authorization = ConversationAuthorization(db)
        self.messages = ConversationMessageRepository(db)

    @staticmethod
    def _validate_uuid(value: UUID) -> None:
        if type(value) is not UUID or value.int == 0:
            raise ConversationClaimError("Invalid identifier.")

    @classmethod
    def _validate_claim(
        cls,
        request_id: UUID,
        generation: int,
    ) -> None:
        cls._validate_uuid(request_id)

        if (
            type(generation) is not int
            or not 1 <= generation <= MAX_CLAIM_GENERATION
        ):
            raise ConversationClaimError("Invalid claim generation.")

    @staticmethod
    def _matches(conversation, request_id, generation) -> bool:
        return (
            conversation.active_request_id == request_id
            and conversation.claim_generation == generation
            and conversation.claim_expires_at is not None
        )

    def acquire(
        self,
        *,
        user_id: UUID,
        conversation_id: UUID,
    ) -> ConversationClaim:
        """Acquire a new server-generated request claim."""

        self._validate_uuid(user_id)
        self._validate_uuid(conversation_id)

        try:
            with self.db.begin():
                conversation = self.authorization.require_active_owner(
                    user_id=user_id,
                    conversation_id=conversation_id,
                    for_update=True,
                )

                # Never automatically replace an expired claim.
                if (
                    conversation.active_request_id is not None
                    or conversation.claim_expires_at is not None
                ):
                    raise ConversationClaimError(
                        "Conversation already has an unresolved request."
                    )

                generation = conversation.claim_generation

                if (
                    type(generation) is not int
                    or not 0 <= generation < MAX_CLAIM_GENERATION
                ):
                    raise ConversationClaimError(
                        "Claim generation unavailable."
                    )

                request_id = uuid4()

                existing = self.messages.list_by_request_id(
                    conversation_id=conversation_id,
                    user_id=user_id,
                    request_id=request_id,
                )

                if existing:
                    raise ConversationClaimError(
                        "Request identifier conflict."
                    )

                expires_at = datetime.now(timezone.utc) + timedelta(
                    seconds=self.ttl_seconds
                )

                conversation.active_request_id = request_id
                conversation.claim_generation = generation + 1
                conversation.claim_expires_at = expires_at

                self.db.flush()

                return ConversationClaim(
                    request_id=request_id,
                    generation=generation + 1,
                    expires_at=expires_at,
                )

        except ConversationClaimError:
            raise
        except Exception:
            raise ConversationClaimError(
                "Unable to acquire conversation claim."
            ) from None

    def require_current(
        self,
        *,
        user_id: UUID,
        conversation_id: UUID,
        request_id: UUID,
        generation: int,
    ) -> None:
        """Check claim ownership, generation and expiration."""

        self._validate_uuid(user_id)
        self._validate_uuid(conversation_id)
        self._validate_claim(request_id, generation)

        try:
            with self.db.begin():
                conversation = self.authorization.require_active_owner(
                    user_id=user_id,
                    conversation_id=conversation_id,
                    for_update=True,
                )

                if not self._matches(
                    conversation, request_id, generation
                ):
                    raise ConversationClaimError(
                        "Conversation claim is no longer current."
                    )

                if (
                    conversation.claim_expires_at
                    <= datetime.now(timezone.utc)
                ):
                    raise ConversationClaimError(
                        "Conversation claim has expired."
                    )

        except ConversationClaimError:
            raise
        except Exception:
            raise ConversationClaimError(
                "Unable to verify conversation claim."
            ) from None

    def release(
        self,
        *,
        user_id: UUID,
        conversation_id: UUID,
        request_id: UUID,
        generation: int,
        worker_stopped: bool,
        financial_state_resolved: bool,
    ) -> None:
        """Release a claim after trusted recovery verification.

        Recovery flags must originate from trusted backend
        orchestration, never the user or language model.
        """

        self._validate_uuid(user_id)
        self._validate_uuid(conversation_id)
        self._validate_claim(request_id, generation)

        if (
            worker_stopped is not True
            or financial_state_resolved is not True
        ):
            raise ConversationClaimError(
                "Conversation recovery is not confirmed."
            )

        try:
            with self.db.begin():
                conversation = self.authorization.require_active_owner(
                    user_id=user_id,
                    conversation_id=conversation_id,
                    for_update=True,
                )

                if not self._matches(
                    conversation, request_id, generation
                ):
                    raise ConversationClaimError(
                        "Conversation claim is no longer current."
                    )

                conversation.active_request_id = None
                conversation.claim_expires_at = None

                # Preserve generation, activity and sequence.
                self.db.flush()

        except ConversationClaimError:
            raise
        except Exception:
            raise ConversationClaimError(
                "Unable to release conversation claim."
            ) from None