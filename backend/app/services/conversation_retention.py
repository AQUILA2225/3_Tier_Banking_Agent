"""Internal conversation retention and cleanup service."""

from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.conversation import (
    Conversation,
    ConversationStatus,
)
from app.repositories.conversation_repository import (
    ConversationRepository,
)


DEFAULT_RETENTION_DAYS = 30
MAX_RETENTION_DAYS = 30
DEFAULT_BATCH_SIZE = 100
MAX_BATCH_SIZE = 100


class ConversationRetentionError(Exception):
    """Safe conversation retention error."""


class ConversationRetentionService:
    """Trusted maintenance service, not a customer-facing API."""

    def __init__(
        self,
        db: Session,
        *,
        retention_days: int = DEFAULT_RETENTION_DAYS,
    ) -> None:
        if (
            type(retention_days) is not int
            or not 1 <= retention_days <= MAX_RETENTION_DAYS
        ):
            raise ConversationRetentionError(
                "Invalid conversation retention period."
            )

        self.db = db
        self.retention_days = retention_days
        self.conversations = ConversationRepository(db)

    @staticmethod
    def _validate_batch_size(batch_size: int) -> None:
        if (
            type(batch_size) is not int
            or not 1 <= batch_size <= MAX_BATCH_SIZE
        ):
            raise ConversationRetentionError(
                "Invalid cleanup batch size."
            )

    @staticmethod
    def _is_eligible(
        conversation: Conversation,
        cutoff: datetime,
    ) -> bool:
        return (
            conversation.status in (
                ConversationStatus.ACTIVE.value,
                ConversationStatus.CLOSED.value,
            )
            and conversation.updated_at <= cutoff
            and conversation.active_request_id is None
            and conversation.claim_expires_at is None
        )

    @staticmethod
    def _build_cleanup_statement(
        cutoff: datetime,
        batch_size: int,
    ):
        return (
            select(Conversation)
            .where(
                Conversation.updated_at <= cutoff,
                Conversation.status.in_(
                    (
                        ConversationStatus.ACTIVE.value,
                        ConversationStatus.CLOSED.value,
                    )
                ),
                Conversation.active_request_id.is_(None),
                Conversation.claim_expires_at.is_(None),
            )
            .order_by(
                Conversation.updated_at.asc(),
                Conversation.id.asc(),
            )
            .limit(batch_size)
            .with_for_update(skip_locked=True)
            .execution_options(populate_existing=True)
        )

    def cleanup_expired(
        self,
        *,
        batch_size: int = DEFAULT_BATCH_SIZE,
    ) -> int:
        """Delete one bounded batch of expired idle conversations.

        Only trusted backend maintenance code may invoke this
        method. It must use a clean, dedicated database session.

        Returns the number of deleted conversations after
        successful transaction completion.
        """

        self._validate_batch_size(batch_size)

        cutoff = datetime.now(timezone.utc) - timedelta(
            days=self.retention_days
        )

        deleted_count = 0

        try:
            with self.db.begin():
                statement = self._build_cleanup_statement(
                    cutoff,
                    batch_size,
                )

                candidates = list(
                    self.db.scalars(statement).all()
                )

                if len(candidates) > batch_size:
                    raise ConversationRetentionError(
                        "Cleanup batch exceeded its limit."
                    )

                for conversation in candidates:
                    if not self._is_eligible(
                        conversation,
                        cutoff,
                    ):
                        continue

                    deleted = self.conversations.delete(
                        conversation_id=conversation.id,
                        user_id=conversation.user_id,
                    )

                    if deleted is not True:
                        raise ConversationRetentionError(
                            "Conversation cleanup failed."
                        )

                    deleted_count += 1

            return deleted_count

        except ConversationRetentionError:
            raise

        except Exception:
            raise ConversationRetentionError(
                "Conversation cleanup failed."
            ) from None