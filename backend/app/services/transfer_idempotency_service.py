from dataclasses import dataclass
from uuid import UUID

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.exceptions import ConflictException

from app.models import Transaction

from app.repositories.transaction_repository import (
    TransactionRepository
)

from app.schemas.transaction import (
    TransferRequest,
    TransactionResponse
)

from app.services.transfer_validation_service import (
    TransferValidationService
)


# --------------------------------------------------
# Idempotency result
# --------------------------------------------------

@dataclass(frozen=True, slots=True)
class IdempotencyResult:

    transaction: TransactionResponse

    created: bool


# --------------------------------------------------
# Idempotency conflict
# --------------------------------------------------

class IdempotencyConflictException(ConflictException):

    def __init__(self):

        super().__init__(
            "Idempotency key has already been used "
            "with a different transfer request."
        )


# --------------------------------------------------
# Transfer idempotency service
# --------------------------------------------------

class TransferIdempotencyService:

    def __init__(self, db: Session):

        self.db = db

        self.transactions = TransactionRepository(db)

        self.validation = TransferValidationService(db)

    # --------------------------------------------------
    # Compare normalized request data
    # --------------------------------------------------

    @staticmethod
    def matches_request(
        transaction: Transaction,
        request: TransferRequest
    ) -> bool:

        return (
            transaction.source_account_id
            == request.source_account_id

            and transaction.beneficiary_id
            == request.beneficiary_id

            and transaction.amount
            == request.amount

            and transaction.idempotency_key
            == request.idempotency_key

            and transaction.description
            == request.description

            and transaction.currency == "INR"
        )

    # --------------------------------------------------
    # Resolve an existing transaction
    # --------------------------------------------------

    def _resolve_existing(
        self,
        transaction: Transaction,
        request: TransferRequest
    ) -> IdempotencyResult:

        if not self.matches_request(
            transaction,
            request
        ):

            raise IdempotencyConflictException()

        return IdempotencyResult(
            transaction=TransactionResponse.model_validate(
                transaction
            ),
            created=False
        )

    # --------------------------------------------------
    # Identify PostgreSQL uniqueness violations
    # --------------------------------------------------

    @staticmethod
    def _is_transaction_unique_violation(
        exc: IntegrityError
    ) -> bool:

        original = exc.orig

        diagnostic = getattr(
            original,
            "diag",
            None
        )

        return (
            getattr(original, "sqlstate", None)
            == "23505"

            and getattr(
                diagnostic,
                "table_name",
                None
            ) == "transactions"
        )

    # --------------------------------------------------
    # Create or retrieve a transfer intent
    # --------------------------------------------------

    def create_or_get(
        self,
        user_id: UUID,
        request: TransferRequest
    ) -> IdempotencyResult:

        if not self.db.in_transaction():

            raise RuntimeError(
                "Idempotency service requires "
                "an active database transaction."
            )

        # Serialize transfer initiation by customer.
        # Authentication and role checks also apply
        # when replaying an existing request.

        self.validation._validate_customer(
            user_id,
            for_update=True
        )

        existing = (
            self.transactions.get_by_idempotency_key(
                user_id=user_id,
                idempotency_key=request.idempotency_key
            )
        )

        # Resolve retries before mutable account
        # and beneficiary validations.

        if existing is not None:

            return self._resolve_existing(
                existing,
                request
            )

        validated = self.validation.validate(
            user_id=user_id,
            request=request,
            for_update=False
        )

        # Flush unrelated pending changes outside
        # the duplicate-handling savepoint.

        self.db.flush()

        try:

            with self.db.begin_nested():

                transaction = self.transactions.create(
                    initiated_by=validated.user_id,
                    source_account_id=(
                        validated.source_account_id
                    ),
                    destination_account_id=(
                        validated.destination_account_id
                    ),
                    beneficiary_id=(
                        validated.beneficiary_id
                    ),
                    amount=validated.amount,
                    idempotency_key=(
                        request.idempotency_key
                    ),
                    description=request.description
                )

                response = (
                    TransactionResponse.model_validate(
                        transaction
                    )
                )

        except IntegrityError as exc:

            if not self._is_transaction_unique_violation(
                exc
            ):

                raise

            # The savepoint has rolled back.
            # Confirm that the requested key exists
            # before treating the error as a replay.

            existing = (
                self.transactions.get_by_idempotency_key(
                    user_id=user_id,
                    idempotency_key=request.idempotency_key
                )
            )

            if existing is None:
                raise

            return self._resolve_existing(
                existing,
                request
            )

        return IdempotencyResult(
            transaction=response,
            created=True
        )