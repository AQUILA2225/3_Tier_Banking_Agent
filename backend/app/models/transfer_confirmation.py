from datetime import datetime
from decimal import Decimal
from uuid import UUID, uuid4

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Numeric,
    String,
    Uuid,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column
from app.db.base import Base

class TransferConfirmation(Base):
    __tablename__ = "transfer_confirmations"
    __table_args__ = (
        ForeignKeyConstraint(
            ["transaction_id", "customer_id"],
            ["transactions.id", "transactions.initiated_by"],
            name="fk_transfer_confirmations_transaction_owner",
            ondelete="RESTRICT",
        ),

        CheckConstraint(
            "amount > 0 AND amount <> 'NaN'::numeric",
            name="valid_amount",
        ),

        CheckConstraint(
            "currency = 'INR'",
            name="valid_currency",
        ),

        CheckConstraint(
            "source_account_id <> destination_account_id",
            name="different_accounts",
        ),

        CheckConstraint(
            "expires_at > issued_at",
            name="valid_expiration",
        ),

        CheckConstraint(
            "expires_at <= issued_at + interval '900 seconds'",
            name="maximum_confirmation_ttl",
        ),

        CheckConstraint(
            "confirmed_at IS NULL OR "
            "(confirmed_at >= issued_at "
            "AND confirmed_at < expires_at)",
            name="valid_confirmation_timestamp",
        ),

        CheckConstraint(
            "consumed_at IS NULL OR "
            "(confirmed_at IS NOT NULL "
            "AND consumed_at >= confirmed_at "
            "AND consumed_at < expires_at)",
            name="valid_consumption_timestamp",
        ),

        CheckConstraint(
            "description IS NULL OR "
            "length(btrim(description)) > 0",
            name="valid_description",
        ),

        Index(
            "ix_transfer_confirmations_transaction_issued",
            "transaction_id",
            "issued_at",
        ),

        Index(
            "ix_transfer_confirmations_customer_issued",
            "customer_id",
            "issued_at",
        ),

        Index(
            "uq_transfer_confirmations_consumed_transaction",
            "transaction_id",
            unique=True,
            postgresql_where=text(
                "consumed_at IS NOT NULL"
            ),
        ),
    )

    id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        primary_key=True,
        default=uuid4,
    )

    transaction_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        nullable=False,
    )

    customer_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey(
            "users.id",
            ondelete="RESTRICT",
        ),
        nullable=False,
    )

    source_account_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey(
            "accounts.id",
            ondelete="RESTRICT",
        ),
        nullable=False,
    )

    destination_account_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey(
            "accounts.id",
            ondelete="RESTRICT",
        ),
        nullable=False,
    )

    beneficiary_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey(
            "beneficiaries.id",
            ondelete="RESTRICT",
        ),
        nullable=False,
    )

    amount: Mapped[Decimal] = mapped_column(
        Numeric(18, 2),
        nullable=False,
    )

    currency: Mapped[str] = mapped_column(
        String(3),
        nullable=False,
        default="INR",
        server_default="INR",
    )

    description: Mapped[str | None] = mapped_column(
        String(255),
        nullable=True,
    )

    issued_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
    )

    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
    )

    confirmed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    consumed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )