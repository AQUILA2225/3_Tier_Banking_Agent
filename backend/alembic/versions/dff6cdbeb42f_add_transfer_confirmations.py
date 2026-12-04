"""add transfer confirmations

Revision ID: dff6cdbeb42f
Revises: d7953082fdd7
Create Date: 2026-12-04 13:12:58.054490

"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# Revision identifiers, used by Alembic.
revision: str = "dff6cdbeb42f"
down_revision: Union[str, Sequence[str], None] = "d7953082fdd7"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""

    # Create the referenced unique constraint first.
    op.create_unique_constraint(
        "uq_transactions_id_initiated_by",
        "transactions",
        ["id", "initiated_by"],
    )

    # Create the transfer confirmations table.
    op.create_table(
        "transfer_confirmations",

        sa.Column(
            "id",
            sa.Uuid(),
            nullable=False,
        ),
        sa.Column(
            "transaction_id",
            sa.Uuid(),
            nullable=False,
        ),
        sa.Column(
            "customer_id",
            sa.Uuid(),
            nullable=False,
        ),
        sa.Column(
            "source_account_id",
            sa.Uuid(),
            nullable=False,
        ),
        sa.Column(
            "destination_account_id",
            sa.Uuid(),
            nullable=False,
        ),
        sa.Column(
            "beneficiary_id",
            sa.Uuid(),
            nullable=False,
        ),
        sa.Column(
            "amount",
            sa.Numeric(precision=18, scale=2),
            nullable=False,
        ),
        sa.Column(
            "currency",
            sa.String(length=3),
            server_default="INR",
            nullable=False,
        ),
        sa.Column(
            "description",
            sa.String(length=255),
            nullable=True,
        ),
        sa.Column(
            "issued_at",
            sa.DateTime(timezone=True),
            nullable=False,
        ),
        sa.Column(
            "expires_at",
            sa.DateTime(timezone=True),
            nullable=False,
        ),
        sa.Column(
            "confirmed_at",
            sa.DateTime(timezone=True),
            nullable=True,
        ),
        sa.Column(
            "consumed_at",
            sa.DateTime(timezone=True),
            nullable=True,
        ),

        # Check constraints
        sa.CheckConstraint(
            "amount > 0 AND amount <> 'NaN'::numeric",
            name=op.f(
                "ck_transfer_confirmations_valid_amount"
            ),
        ),
        sa.CheckConstraint(
            "currency = 'INR'",
            name=op.f(
                "ck_transfer_confirmations_valid_currency"
            ),
        ),
        sa.CheckConstraint(
            "expires_at <= issued_at + interval '900 seconds'",
            name=op.f(
                "ck_transfer_confirmations_maximum_confirmation_ttl"
            ),
        ),
        sa.CheckConstraint(
            "confirmed_at IS NULL OR "
            "(confirmed_at >= issued_at "
            "AND confirmed_at < expires_at)",
            name=op.f(
                "ck_transfer_confirmations_valid_confirmation_timestamp"
            ),
        ),
        sa.CheckConstraint(
            "consumed_at IS NULL OR "
            "(confirmed_at IS NOT NULL "
            "AND consumed_at >= confirmed_at "
            "AND consumed_at < expires_at)",
            name=op.f(
                "ck_transfer_confirmations_valid_consumption_timestamp"
            ),
        ),
        sa.CheckConstraint(
            "description IS NULL OR "
            "length(btrim(description)) > 0",
            name=op.f(
                "ck_transfer_confirmations_valid_description"
            ),
        ),
        sa.CheckConstraint(
            "expires_at > issued_at",
            name=op.f(
                "ck_transfer_confirmations_valid_expiration"
            ),
        ),
        sa.CheckConstraint(
            "source_account_id <> destination_account_id",
            name=op.f(
                "ck_transfer_confirmations_different_accounts"
            ),
        ),

        # Foreign key constraints
        sa.ForeignKeyConstraint(
            ["beneficiary_id"],
            ["beneficiaries.id"],
            name=op.f(
                "fk_transfer_confirmations_beneficiary_id_beneficiaries"
            ),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["customer_id"],
            ["users.id"],
            name=op.f(
                "fk_transfer_confirmations_customer_id_users"
            ),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["destination_account_id"],
            ["accounts.id"],
            name=op.f(
                "fk_transfer_confirmations_destination_account_id_accounts"
            ),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["source_account_id"],
            ["accounts.id"],
            name=op.f(
                "fk_transfer_confirmations_source_account_id_accounts"
            ),
            ondelete="RESTRICT",
        ),

        # Composite transaction ownership constraint
        sa.ForeignKeyConstraint(
            ["transaction_id", "customer_id"],
            ["transactions.id", "transactions.initiated_by"],
            name="fk_transfer_confirmations_transaction_owner",
            ondelete="RESTRICT",
        ),

        # Primary key
        sa.PrimaryKeyConstraint(
            "id",
            name=op.f("pk_transfer_confirmations"),
        ),
    )

    # Create indexes after creating the table.
    op.create_index(
        "ix_transfer_confirmations_customer_issued",
        "transfer_confirmations",
        ["customer_id", "issued_at"],
        unique=False,
    )

    op.create_index(
        "ix_transfer_confirmations_transaction_issued",
        "transfer_confirmations",
        ["transaction_id", "issued_at"],
        unique=False,
    )

    op.create_index(
        "uq_transfer_confirmations_consumed_transaction",
        "transfer_confirmations",
        ["transaction_id"],
        unique=True,
        postgresql_where=sa.text(
            "consumed_at IS NOT NULL"
        ),
    )


def downgrade() -> None:
    """Downgrade schema."""

    # Remove indexes first.
    op.drop_index(
        "uq_transfer_confirmations_consumed_transaction",
        table_name="transfer_confirmations",
        postgresql_where=sa.text(
            "consumed_at IS NOT NULL"
        ),
    )

    op.drop_index(
        "ix_transfer_confirmations_transaction_issued",
        table_name="transfer_confirmations",
    )

    op.drop_index(
        "ix_transfer_confirmations_customer_issued",
        table_name="transfer_confirmations",
    )

    # Remove the dependent table and its foreign keys.
    op.drop_table("transfer_confirmations")

    # Remove the referenced unique constraint last.
    op.drop_constraint(
        "uq_transactions_id_initiated_by",
        "transactions",
        type_="unique",
    )