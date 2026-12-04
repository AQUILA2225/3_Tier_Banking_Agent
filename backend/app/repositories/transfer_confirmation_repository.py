from datetime import datetime, timedelta
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.exceptions import ConflictException
from app.models import TransferConfirmation
from app.schemas.confirmation import TransferSnapshot


class TransferConfirmationRepository:

    def __init__(self, db: Session):

        self.db = db

    def _require_transaction(self) -> None:

        if not self.db.in_transaction():
            raise RuntimeError(
                "Confirmation repository requires "
                "an active database transaction."
            )

    @staticmethod
    def _validate_timestamp(value: datetime) -> None:

        if (
            not isinstance(value, datetime)
            or value.utcoffset() != timedelta(0)
        ):
            raise ValueError(
                "Timestamp must be timezone-aware UTC."
            )

    # --------------------------------------------------
    # Create confirmation
    # --------------------------------------------------

    def create(
        self,
        *,
        transfer: TransferSnapshot,
        issued_at: datetime,
        expires_at: datetime,
    ) -> TransferConfirmation:

        self._require_transaction()

        if not isinstance(transfer, TransferSnapshot):
            raise TypeError(
                "transfer must be a TransferSnapshot."
            )

        self._validate_timestamp(issued_at)
        self._validate_timestamp(expires_at)

        if not (
            timedelta(0)
            < expires_at - issued_at
            <= timedelta(seconds=900)
        ):
            raise ValueError(
                "Invalid confirmation validity period."
            )

        confirmation = TransferConfirmation(
            transaction_id=transfer.transaction_id,
            customer_id=transfer.customer_id,
            source_account_id=transfer.source_account_id,
            destination_account_id=(
                transfer.destination_account_id
            ),
            beneficiary_id=transfer.beneficiary_id,
            amount=transfer.amount,
            currency=transfer.currency,
            description=transfer.description,
            issued_at=issued_at,
            expires_at=expires_at,
            confirmed_at=None,
            consumed_at=None,
        )

        self.db.add(confirmation)
        self.db.flush()

        return confirmation

    # --------------------------------------------------
    # Retrieve customer-owned confirmation
    # --------------------------------------------------

    def get_by_id_and_customer_id(
        self,
        confirmation_id: UUID,
        customer_id: UUID,
        *,
        for_update: bool = False,
    ) -> TransferConfirmation | None:

        if for_update:
            self._require_transaction()

        statement = select(TransferConfirmation).where(
            TransferConfirmation.id == confirmation_id,
            TransferConfirmation.customer_id == customer_id,
        )

        if for_update:
            statement = statement.with_for_update()

        return self.db.scalar(
            statement.execution_options(
                populate_existing=True
            )
        )

    # --------------------------------------------------
    # Retrieve latest confirmation attempt
    # --------------------------------------------------

    def get_latest(
        self,
        transaction_id: UUID,
        customer_id: UUID,
        *,
        for_update: bool = False,
    ) -> TransferConfirmation | None:

        if for_update:
            self._require_transaction()

        statement = (
            select(TransferConfirmation)
            .where(
                TransferConfirmation.transaction_id
                == transaction_id,

                TransferConfirmation.customer_id
                == customer_id,
            )
            .order_by(
                TransferConfirmation.issued_at.desc(),
                TransferConfirmation.id.desc(),
            )
            .limit(1)
        )

        if for_update:
            statement = statement.with_for_update()

        return self.db.scalar(
            statement.execution_options(
                populate_existing=True
            )
        )

    # --------------------------------------------------
    # Retrieve consumed confirmation
    # --------------------------------------------------

    def get_consumed(
        self,
        transaction_id: UUID,
        customer_id: UUID,
        *,
        for_update: bool = False,
    ) -> TransferConfirmation | None:

        if for_update:
            self._require_transaction()

        statement = select(TransferConfirmation).where(
            TransferConfirmation.transaction_id
            == transaction_id,

            TransferConfirmation.customer_id
            == customer_id,

            TransferConfirmation.consumed_at.is_not(None),
        )

        if for_update:
            statement = statement.with_for_update()

        return self.db.execute(
            statement.execution_options(
                populate_existing=True
            )
        ).scalar_one_or_none()

    # --------------------------------------------------
    # Record customer confirmation
    # --------------------------------------------------

    def mark_confirmed(
        self,
        confirmation_id: UUID,
        customer_id: UUID,
        *,
        confirmed_at: datetime,
    ) -> TransferConfirmation:

        self._require_transaction()
        self._validate_timestamp(confirmed_at)

        confirmation = self.get_by_id_and_customer_id(
            confirmation_id=confirmation_id,
            customer_id=customer_id,
            for_update=True,
        )

        if confirmation is None:
            raise ConflictException(
                "Confirmation is unavailable."
            )

        if confirmation.consumed_at is not None:
            raise ConflictException(
                "Confirmation has already been consumed."
            )

        if confirmation.confirmed_at is not None:
            raise ConflictException(
                "Confirmation has already been recorded."
            )

        if not (
            confirmation.issued_at
            <= confirmed_at
            < confirmation.expires_at
        ):
            raise ConflictException(
                "Confirmation is expired or invalid."
            )

        confirmation.confirmed_at = confirmed_at

        self.db.flush()

        return confirmation

    # --------------------------------------------------
    # Consume confirmation
    # --------------------------------------------------

    def mark_consumed(
        self,
        confirmation_id: UUID,
        customer_id: UUID,
        *,
        consumed_at: datetime,
    ) -> TransferConfirmation:

        self._require_transaction()
        self._validate_timestamp(consumed_at)

        confirmation = self.get_by_id_and_customer_id(
            confirmation_id=confirmation_id,
            customer_id=customer_id,
            for_update=True,
        )

        if confirmation is None:
            raise ConflictException(
                "Confirmation is unavailable."
            )

        if confirmation.consumed_at is not None:
            raise ConflictException(
                "Confirmation has already been consumed."
            )

        if confirmation.confirmed_at is None:
            raise ConflictException(
                "Customer confirmation is required."
            )

        if not (
            confirmation.confirmed_at
            <= consumed_at
            < confirmation.expires_at
        ):
            raise ConflictException(
                "Confirmation is expired or invalid."
            )

        existing = self.get_consumed(
            transaction_id=confirmation.transaction_id,
            customer_id=customer_id,
        )

        if existing is not None:
            raise ConflictException(
                "Transaction already has a consumed confirmation."
            )

        confirmation.consumed_at = consumed_at

        self.db.flush()

        return confirmation