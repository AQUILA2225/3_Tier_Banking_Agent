"""Persistent, validated conversation message metadata.

Only the conversation persistence service may write permitted, sanitized
messages. Database constraints enforce structure, not content safety,
authorization, turn atomicity or provenance. Raw tool traces, system
instructions, credentials and financial authorization evidence do not belong
in this table.
"""
from datetime import datetime
from enum import Enum
from uuid import UUID, uuid4

from sqlalchemy import (
    CheckConstraint, DateTime, ForeignKey, Integer, String, Text,
    UniqueConstraint, Uuid, func,
)
from sqlalchemy.orm import Mapped, backref, mapped_column, relationship

from app.db.base import Base
from app.models.conversation import Conversation


class MessageRole(str, Enum):
    """Persistence roles; values agree with the existing response schema."""

    USER = "USER"
    ASSISTANT = "ASSISTANT"


class ConversationMessage(Base):
    __tablename__ = "conversation_messages"

    __table_args__ = (
        CheckConstraint(
            "id <> '00000000-0000-0000-0000-000000000000'::uuid",
            name="nonzero_id",
        ),
        CheckConstraint(
            "conversation_id <> '00000000-0000-0000-0000-000000000000'::uuid",
            name="nonzero_conversation_id",
        ),
        CheckConstraint(
            "request_id <> '00000000-0000-0000-0000-000000000000'::uuid",
            name="nonzero_request_id",
        ),
        CheckConstraint(
            "role IN ('USER', 'ASSISTANT')",
            name="valid_role",
        ),
        CheckConstraint(
            "sequence_number BETWEEN 1 AND 2147483647",
            name="valid_sequence_number",
        ),
        CheckConstraint(
            "content ~ '[^[:space:]]'",
            name="nonblank_content",
        ),
        CheckConstraint(
            "(role = 'USER' AND char_length(content) BETWEEN 1 AND 2000) OR "
            "(role = 'ASSISTANT' AND char_length(content) BETWEEN 1 AND 4000)",
            name="valid_role_content_length",
        ),
        # The unique B-tree also supports ordered, conversation-scoped
        # history retrieval. Don't add a redundant single-column index.
        UniqueConstraint(
            "conversation_id", "sequence_number",
            name="uq_conversation_messages_sequence",
        ),
        # A completed turn may store one USER and one ASSISTANT message
        # for the same trusted request. Separate conversations can reuse
        # a request identifier structurally; authorization and collision
        # handling belong to the trusted persistence service.
        UniqueConstraint(
            "conversation_id", "request_id", "role",
            name="uq_conversation_messages_request_role",
        ),
    )

    id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        primary_key=True,
        default=uuid4,
    )

    conversation_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("conversations.id", ondelete="CASCADE"),
        nullable=False,
    )

    role: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
    )

    content: Mapped[str] = mapped_column(
        Text,
        nullable=False,
    )

    sequence_number: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
    )

    # A backend-established correlation identifier, not authorization
    # evidence or a financial operation idempotency key.
    request_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        nullable=False,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    # Deleting a conversation deletes only its dependent message rows via
    # PostgreSQL CASCADE. Never cascade deletion from a message to its
    # conversation or user. Do not enable ORM delete-orphan on collection
    # removal: individual message deletion is not a lifecycle operation.
    conversation: Mapped[Conversation] = relationship(
        Conversation,
        foreign_keys=[conversation_id],
        backref=backref(
            "messages",
            order_by=lambda: ConversationMessage.sequence_number,
            passive_deletes="all",
        ),
    )
