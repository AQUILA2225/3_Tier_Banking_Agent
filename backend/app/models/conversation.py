"""Persistent conversation metadata.

Ownership, lifecycle, sequence allocation and lease operations must go through
the authorized conversation service. Constraints are defense in depth, not
proof that the caller is authorized. No financial evidence is stored here.
"""
from datetime import datetime
from enum import Enum
from typing import TYPE_CHECKING
from uuid import UUID, uuid4

from sqlalchemy import (
    BigInteger, CheckConstraint, DateTime, ForeignKey, Index, Integer,
    String, Uuid, func, text,
)
from sqlalchemy.orm import Mapped, backref, mapped_column, relationship

from app.db.base import Base

if TYPE_CHECKING:
    from app.models.user import User


class ConversationStatus(str, Enum):
    """Persistence lifecycle values; must agree with the public schema."""

    ACTIVE = "ACTIVE"
    CLOSED = "CLOSED"


class Conversation(Base):
    __tablename__ = "conversations"

    __table_args__ = (
        CheckConstraint(
            "id <> '00000000-0000-0000-0000-000000000000'::uuid",
            name="nonzero_id",
        ),
        CheckConstraint(
            "user_id <> '00000000-0000-0000-0000-000000000000'::uuid",
            name="nonzero_user_id",
        ),
        CheckConstraint(
            "status IN ('ACTIVE', 'CLOSED')",
            name="valid_status",
        ),
        CheckConstraint(
            "updated_at >= created_at",
            name="valid_timestamps",
        ),
        CheckConstraint(
            "last_sequence BETWEEN 0 AND 2147483647",
            name="valid_last_sequence",
        ),
        CheckConstraint(
            "claim_generation >= 0",
            name="valid_claim_generation",
        ),
        CheckConstraint(
            "(active_request_id IS NULL AND claim_expires_at IS NULL) OR "
            "(active_request_id IS NOT NULL AND claim_expires_at IS NOT NULL)",
            name="consistent_claim",
        ),
        CheckConstraint(
            "active_request_id IS NULL OR "
            "active_request_id <> '00000000-0000-0000-0000-000000000000'::uuid",
            name="nonzero_active_request",
        ),
        CheckConstraint(
            "active_request_id IS NULL OR claim_generation > 0",
            name="active_claim_generation",
        ),
        CheckConstraint(
            "status <> 'CLOSED' OR active_request_id IS NULL",
            name="closed_without_claim",
        ),
        # With user_id fixed, a backward B-tree scan orders updated_at
        # and id descending for stable owner-scoped pagination.
        Index("ix_conversations_user_updated_id", "user_id", "updated_at", "id"),
        Index("ix_conversations_updated_at", "updated_at"),
    )

    id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        primary_key=True,
        default=uuid4,
    )

    user_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )

    status: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default=ConversationStatus.ACTIVE.value,
        server_default=ConversationStatus.ACTIVE.value,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    # Activity time is deliberately managed by the lifecycle/persistence
    # service. Acquiring or releasing a claim MUST NOT extend retention.
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    # Zero means no committed messages. The atomic persistence service
    # allocates sequences under a short owner-row lock.
    last_sequence: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default=text("0"),
    )

    # A claim is internal-only and scoped to a trusted request ID.
    active_request_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        nullable=True,
    )

    claim_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    # The service increments this monotonically when claiming. Expiry alone
    # does not prove that a worker or a banking mutation has stopped.
    claim_generation: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False,
        default=0,
        server_default=text("0"),
    )

    # Use an explicit reverse relationship without rewriting the existing
    # User model. RESTRICT is enforced by PostgreSQL on owner deletion.
    user: Mapped["User"] = relationship(
        backref=backref("conversations", passive_deletes="all"),
        foreign_keys=[user_id],
    )
