from datetime import datetime, timedelta, timezone
from uuid import UUID

from sqlalchemy.orm import Session

from app.core.exceptions import (
    ConflictException,
    NotFoundException,
)
from app.guardrails.config import (
    DEFAULT_GUARDRAIL_CONFIG,
    GuardrailConfig,
)
from app.models import (
    Transaction,
    TransactionStatus,
    TransferConfirmation,
)
from app.repositories.transaction_repository import (
    TransactionRepository,
)
from app.repositories.transfer_confirmation_repository import (
    TransferConfirmationRepository,
)
from app.schemas.confirmation import (
    ConfirmationEvidence,
    TransferSnapshot,
)
from app.services.transfer_validation_service import (
    TransferValidationService,
)


class TransferConfirmationService:

    _CONFIRMABLE_STATUSES = frozenset({
        TransactionStatus.PENDING.value,
        TransactionStatus.PENDING_REVIEW.value,
    })

    def __init__(
        self,
        db: Session,
        config: GuardrailConfig = DEFAULT_GUARDRAIL_CONFIG,
    ):

        if not isinstance(config, GuardrailConfig):
            raise TypeError(
                "config must be a GuardrailConfig instance."
            )

        self.db = db
        self.config = config

        self.transactions = TransactionRepository(db)

        self.confirmations = (
            TransferConfirmationRepository(db)
        )

        self.validation = TransferValidationService(db)

    # --------------------------------------------------
    # Transaction boundaries
    # --------------------------------------------------

    def _require_clean_session(self) -> None:

        if self.db.in_transaction():
            raise RuntimeError(
                "Confirmation service requires "
                "a clean database session."
            )

    def _require_active_transaction(self) -> None:

        if not self.db.in_transaction():
            raise RuntimeError(
                "Confirmation operation requires "
                "an active database transaction."
            )

    # --------------------------------------------------
    # Trusted timestamps
    # --------------------------------------------------

    @staticmethod
    def _now() -> datetime:

        return datetime.now(timezone.utc)

    @staticmethod
    def _to_utc(
        value: datetime | None,
    ) -> datetime | None:

        if value is None:
            return None

        if value.utcoffset() is None:
            raise ValueError(
                "Timestamp must be timezone-aware."
            )

        return value.astimezone(timezone.utc)

    # --------------------------------------------------
    # Lock authenticated customer and owned transaction
    # --------------------------------------------------

    def _lock_owned_transaction(
        self,
        *,
        user_id: UUID,
        transaction_id: UUID,
    ) -> Transaction:

        self._require_active_transaction()

        self.validation._validate_customer(
            user_id,
            for_update=True,
        )

        transaction = (
            self.transactions.get_by_id_and_user_id(
                transaction_id=transaction_id,
                user_id=user_id,
                for_update=True,
            )
        )

        if transaction is None:
            raise NotFoundException(
                "Transaction not found."
            )

        return transaction

    # --------------------------------------------------
    # Validate transaction status
    # --------------------------------------------------

    def _validate_confirmable_status(
        self,
        transaction: Transaction,
    ) -> None:

        if (
            transaction.status
            not in self._CONFIRMABLE_STATUSES
        ):
            raise ConflictException(
                "Transaction is not eligible "
                "for customer confirmation."
            )

    # --------------------------------------------------
    # Build trusted transaction snapshot
    # --------------------------------------------------

    @staticmethod
    def _build_snapshot(
        transaction: Transaction,
    ) -> TransferSnapshot:

        return TransferSnapshot(
            customer_id=transaction.initiated_by,
            transaction_id=transaction.id,
            source_account_id=transaction.source_account_id,
            beneficiary_id=transaction.beneficiary_id,
            destination_account_id=(
                transaction.destination_account_id
            ),
            amount=transaction.amount,
            currency=transaction.currency,
            description=transaction.description,
        )

    # --------------------------------------------------
    # Build evidence from persisted confirmation
    # --------------------------------------------------

    @classmethod
    def _build_evidence(
        cls,
        confirmation: TransferConfirmation,
    ) -> ConfirmationEvidence:

        transfer = TransferSnapshot(
            customer_id=confirmation.customer_id,
            transaction_id=confirmation.transaction_id,
            source_account_id=confirmation.source_account_id,
            beneficiary_id=confirmation.beneficiary_id,
            destination_account_id=(
                confirmation.destination_account_id
            ),
            amount=confirmation.amount,
            currency=confirmation.currency,
            description=confirmation.description,
        )

        return ConfirmationEvidence(
            confirmation_id=confirmation.id,
            transfer=transfer,
            issued_at=cls._to_utc(
                confirmation.issued_at
            ),
            expires_at=cls._to_utc(
                confirmation.expires_at
            ),
            confirmed_at=cls._to_utc(
                confirmation.confirmed_at
            ),
            consumed_at=cls._to_utc(
                confirmation.consumed_at
            ),
        )

    # --------------------------------------------------
    # Validate persisted confirmation evidence
    # --------------------------------------------------

    def _validate_evidence(
        self,
        *,
        evidence: ConfirmationEvidence,
        snapshot: TransferSnapshot,
        now: datetime,
        require_confirmed: bool,
    ) -> None:

        if evidence.transfer != snapshot:
            raise ConflictException(
                "Confirmation does not match "
                "the transaction details."
            )

        maximum_ttl = timedelta(
            seconds=self.config.confirmation_ttl_seconds
        )

        if (
            evidence.expires_at - evidence.issued_at
            > maximum_ttl
        ):
            raise ConflictException(
                "Invalid confirmation validity period."
            )

        if evidence.issued_at > now:
            raise ConflictException(
                "Invalid confirmation timestamp."
            )

        if evidence.consumed_at is not None:
            raise ConflictException(
                "Confirmation has already been consumed."
            )

        if now >= evidence.expires_at:
            raise ConflictException(
                "Confirmation has expired."
            )

        if (
            evidence.confirmed_at is not None
            and evidence.confirmed_at > now
        ):
            raise ConflictException(
                "Invalid confirmation timestamp."
            )

        if (
            require_confirmed
            and evidence.confirmed_at is None
        ):
            raise ConflictException(
                "Explicit customer confirmation is required."
            )

    # --------------------------------------------------
    # Prevent additional consent after consumption
    # --------------------------------------------------

    def _ensure_not_consumed(
        self,
        transaction: Transaction,
    ) -> None:

        consumed = self.confirmations.get_consumed(
            transaction_id=transaction.id,
            customer_id=transaction.initiated_by,
            for_update=True,
        )

        if consumed is not None:
            raise ConflictException(
                "Transaction already has "
                "consumed confirmation evidence."
            )

    # --------------------------------------------------
    # Retrieve latest owned confirmation
    # --------------------------------------------------

    def _get_latest_confirmation(
        self,
        *,
        transaction: Transaction,
        confirmation_id: UUID,
    ) -> TransferConfirmation:

        confirmation = self.confirmations.get_latest(
            transaction_id=transaction.id,
            customer_id=transaction.initiated_by,
            for_update=True,
        )

        if (
            confirmation is None
            or confirmation.id != confirmation_id
        ):
            raise ConflictException(
                "Confirmation is unavailable or superseded."
            )

        return confirmation

    # --------------------------------------------------
    # Issue confirmation inside an active transaction
    # --------------------------------------------------

    def issue_in_transaction(
        self,
        *,
        user_id: UUID,
        transaction_id: UUID,
    ) -> ConfirmationEvidence:

        transaction = self._lock_owned_transaction(
            user_id=user_id,
            transaction_id=transaction_id,
        )

        self._validate_confirmable_status(transaction)
        self._ensure_not_consumed(transaction)

        snapshot = self._build_snapshot(transaction)

        latest = self.confirmations.get_latest(
            transaction_id=transaction_id,
            customer_id=user_id,
            for_update=True,
        )

        now = self._now()

        if latest is not None:

            evidence = self._build_evidence(latest)

            if evidence.issued_at > now:
                raise ConflictException(
                    "Invalid confirmation timestamp."
                )

            if (
                evidence.confirmed_at is not None
                and evidence.confirmed_at > now
            ):
                raise ConflictException(
                    "Invalid confirmation timestamp."
                )

            if now < evidence.expires_at:

                self._validate_evidence(
                    evidence=evidence,
                    snapshot=snapshot,
                    now=now,
                    require_confirmed=False,
                )

                # Reuse an existing valid confirmation.
                return evidence

        confirmation = self.confirmations.create(
            transfer=snapshot,
            issued_at=now,
            expires_at=now + timedelta(
                seconds=self.config.confirmation_ttl_seconds
            ),
        )

        return self._build_evidence(confirmation)

    # --------------------------------------------------
    # Standalone confirmation issuance
    # --------------------------------------------------

    def issue_confirmation(
        self,
        *,
        user_id: UUID,
        transaction_id: UUID,
    ) -> ConfirmationEvidence:

        self._require_clean_session()

        with self.db.begin():

            evidence = self.issue_in_transaction(
                user_id=user_id,
                transaction_id=transaction_id,
            )

        return evidence

    # --------------------------------------------------
    # Record explicit customer consent
    # --------------------------------------------------

    def confirm_in_transaction(
        self,
        *,
        user_id: UUID,
        transaction_id: UUID,
        confirmation_id: UUID,
    ) -> ConfirmationEvidence:

        transaction = self._lock_owned_transaction(
            user_id=user_id,
            transaction_id=transaction_id,
        )

        self._validate_confirmable_status(transaction)
        self._ensure_not_consumed(transaction)

        confirmation = self._get_latest_confirmation(
            transaction=transaction,
            confirmation_id=confirmation_id,
        )

        snapshot = self._build_snapshot(transaction)

        evidence = self._build_evidence(confirmation)

        now = self._now()

        self._validate_evidence(
            evidence=evidence,
            snapshot=snapshot,
            now=now,
            require_confirmed=False,
        )

        confirmation = self.confirmations.mark_confirmed(
            confirmation_id=confirmation_id,
            customer_id=user_id,
            confirmed_at=now,
        )

        return self._build_evidence(confirmation)


    def confirm_transfer(
        self,
        *,
        user_id: UUID,
        transaction_id: UUID,
        confirmation_id: UUID,
    ) -> ConfirmationEvidence:

        self._require_clean_session()

        with self.db.begin():

            result = self.confirm_in_transaction(
                user_id=user_id,
                transaction_id=transaction_id,
                confirmation_id=confirmation_id,
            )

        return result
    # --------------------------------------------------
    # Consume verified confirmation atomically
    # --------------------------------------------------

    def consume_in_transaction(
        self,
        *,
        user_id: UUID,
        transaction_id: UUID,
        confirmation_id: UUID,
    ) -> ConfirmationEvidence:

        transaction = self._lock_owned_transaction(
            user_id=user_id,
            transaction_id=transaction_id,
        )

        self._validate_confirmable_status(transaction)
        self._ensure_not_consumed(transaction)

        confirmation = self._get_latest_confirmation(
            transaction=transaction,
            confirmation_id=confirmation_id,
        )

        snapshot = self._build_snapshot(transaction)

        evidence = self._build_evidence(confirmation)

        now = self._now()

        self._validate_evidence(
            evidence=evidence,
            snapshot=snapshot,
            now=now,
            require_confirmed=True,
        )

        confirmation = self.confirmations.mark_consumed(
            confirmation_id=confirmation_id,
            customer_id=user_id,
            consumed_at=now,
        )

        return self._build_evidence(confirmation)
    
    def verify_consumed_in_transaction(
        self,
        *,
        user_id: UUID,
        transaction_id: UUID,
        ) -> ConfirmationEvidence:

        self._require_active_transaction()

        # 1. Validate customer and lock owned transaction.

        transaction = self._lock_owned_transaction(
            user_id=user_id,
            transaction_id=transaction_id,
        )

        # 2. Execution requires an approved transaction.

        if transaction.status != TransactionStatus.APPROVED.value:

            raise ConflictException(
                "Transaction is not approved for execution."
            )

        # 3. Retrieve and lock consumed confirmation evidence.

        confirmation = self.confirmations.get_consumed(
            transaction_id=transaction_id,
            customer_id=user_id,
            for_update=True,
        )

        if confirmation is None:

            raise ConflictException(
                "Accepted customer confirmation is required."
            )

        # 4. Validate persisted confirmation structure.

        try:

            evidence = self._build_evidence(confirmation)

            snapshot = self._build_snapshot(transaction)

        except (ValueError, TypeError) as exc:

            raise ConflictException(
                "Invalid persisted confirmation evidence."
            ) from exc

        # 5. Verify exact transaction snapshot.

        if evidence.transfer != snapshot:

            raise ConflictException(
                "Confirmed transaction details no longer match."
            )

        # 6. Verify confirmation validity period.

        maximum_ttl = timedelta(
            seconds=self.config.confirmation_ttl_seconds
        )

        if (
            evidence.expires_at - evidence.issued_at
            > maximum_ttl
        ):

            raise ConflictException(
                "Invalid confirmation validity period."
            )

        # 7. Verify confirmation lifecycle.

        if (
            evidence.confirmed_at is None
            or evidence.consumed_at is None
        ):

            raise ConflictException(
                "Incomplete customer confirmation evidence."
            )

        now = self._now()

        if not (
            evidence.issued_at
            <= evidence.confirmed_at
            <= evidence.consumed_at
            < evidence.expires_at
        ):

            raise ConflictException(
                "Invalid confirmation lifecycle."
            )

        if evidence.consumed_at > now:

            raise ConflictException(
                "Invalid confirmation consumption timestamp."
            )

        # 8. Ensure consumed evidence is the latest attempt.

        latest = self.confirmations.get_latest(
            transaction_id=transaction_id,
            customer_id=user_id,
            for_update=True,
        )

        if (
            latest is None
            or latest.id != evidence.confirmation_id
        ):

            raise ConflictException(
                "Conflicting confirmation evidence."
            )

        return evidence