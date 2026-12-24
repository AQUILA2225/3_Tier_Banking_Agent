"""Ownership-scoped persistence for conversation metadata.

The caller must authenticate and authorize the customer before using this
repository. All transaction boundaries belong to the service. No commit,
rollback, global conversation lookup, LLM invocation or claim recovery here.
"""
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.conversation import Conversation, ConversationStatus


def _require_uuid(value: object) -> None:
    if type(value) is not UUID or value.int == 0:
        raise ValueError("Invalid conversation identifier.")


def _require_page(limit: int, offset: int) -> None:
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError("Invalid conversation page limit.")
    if type(offset) is not int or not 0 <= offset <= 10000:
        raise ValueError("Invalid conversation page offset.")


class ConversationRepository:
    """Use the caller's short-lived SQLAlchemy session."""

    def __init__(self, db: Session):
        self.db = db

    def create(self, *, user_id: UUID) -> Conversation:
        """Create an active conversation for the trusted owner; flush only."""
        _require_uuid(user_id)
        conversation = Conversation(
            user_id=user_id,
            status=ConversationStatus.ACTIVE.value,
            last_sequence=0,
            claim_generation=0,
        )
        self.db.add(conversation)
        self.db.flush()
        return conversation

    def get_by_id_and_user_id(
        self,
        conversation_id: UUID,
        user_id: UUID,
        *,
        for_update: bool = False,
    ) -> Conversation | None:
        """Find an owned row, optionally lock it in the caller's transaction.

        Missing and foreign conversations both return None. The row lock is
        suitable only for short database operations, never an LLM call.
        """
        _require_uuid(conversation_id)
        _require_uuid(user_id)
        if type(for_update) is not bool:
            raise ValueError("Invalid conversation lock option.")
        statement = select(Conversation).where(
            Conversation.id == conversation_id,
            Conversation.user_id == user_id,
        )
        if for_update:
            statement = statement.with_for_update()
        return self.db.scalar(statement.execution_options(populate_existing=True))

    def list_by_user_id(
        self,
        user_id: UUID,
        *,
        limit: int = 20,
        offset: int = 0,
    ) -> list[Conversation]:
        """Return a bounded owner-scoped page, newest activity first."""
        _require_uuid(user_id)
        _require_page(limit, offset)
        return self._list(user_id, limit=limit, offset=offset)

    def list_page_by_user_id(
        self,
        user_id: UUID,
        *,
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[Conversation], bool]:
        """Return a page and has_more from a single limit+1 query.

        The extra row is internal only. It is not returned to the caller.
        This avoids a separate count query for has_more.
        """
        _require_uuid(user_id)
        _require_page(limit, offset)
        rows = self._list(user_id, limit=limit + 1, offset=offset)
        return rows[:limit], len(rows) > limit

    def _list(
        self, user_id: UUID, *, limit: int, offset: int,
    ) -> list[Conversation]:
        statement = (
            select(Conversation)
            .where(Conversation.user_id == user_id)
            .order_by(Conversation.updated_at.desc(), Conversation.id.desc())
            .limit(limit)
            .offset(offset)
            .execution_options(populate_existing=True)
        )
        return list(self.db.scalars(statement).all())

    def count_by_user_id(self, user_id: UUID) -> int:
        """Count only the trusted owner's rows."""
        _require_uuid(user_id)
        statement = select(func.count(Conversation.id)).where(
            Conversation.user_id == user_id
        )
        return int(self.db.scalar(statement) or 0)

    @staticmethod
    def _require_idle(conversation: Conversation) -> None:
        # Expiry is not proof that an external worker stopped. Never clear
        # a claim here, even an expired one. Recovery is Step 9.8.13.
        if conversation.active_request_id is not None or conversation.claim_expires_at is not None:
            raise ValueError("Conversation has an active request.")

    def close(self, *, conversation_id: UUID, user_id: UUID) -> Conversation | None:
        """Close an owned idle row; repeated close is idempotent.

        Do not change updated_at: retention uses last successful activity.
        A close does not authorize a future request or reopen a conversation.
        """
        conversation = self.get_by_id_and_user_id(
            conversation_id, user_id, for_update=True,
        )
        if conversation is None:
            return None
        self._require_idle(conversation)
        if conversation.status == ConversationStatus.CLOSED.value:
            return conversation
        if conversation.status != ConversationStatus.ACTIVE.value:
            raise ValueError("Invalid conversation status.")
        conversation.status = ConversationStatus.CLOSED.value
        self.db.flush()
        return conversation

    def delete(self, *, conversation_id: UUID, user_id: UUID) -> bool:
        """Delete an owned idle conversation and its dependent messages.

        Return False for missing/foreign rows; propagate database failures.
        PostgreSQL cascades only the conversation's message rows. The caller
        controls commit/rollback and the user-facing error.
        """
        conversation = self.get_by_id_and_user_id(
            conversation_id, user_id, for_update=True,
        )
        if conversation is None:
            return False
        self._require_idle(conversation)
        if conversation.status not in (
            ConversationStatus.ACTIVE.value, ConversationStatus.CLOSED.value,
        ):
            raise ValueError("Invalid conversation status.")
        self.db.delete(conversation)
        self.db.flush()
        return True
