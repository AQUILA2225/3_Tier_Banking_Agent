from uuid import UUID

from sqlalchemy.orm import Session

from app.core.exceptions import (
    ConflictException,
    NotFoundException
)

from app.models import (
    AuditLog,
    TransactionStatus
)

from app.repositories.account_repository import (
    AccountRepository
)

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

from app.workflows.transaction_states import (
    TransactionStateMachine
)
from app.fraud.execution_guard import FraudExecutionGuard
from app.services.transfer_confirmation_service import (
    TransferConfirmationService,
)
class TransferExecutionService:

    def __init__(self, db: Session):

        self.db = db
        self.accounts = AccountRepository(db)
        self.transactions = TransactionRepository(db)
        self.validation = TransferValidationService(db)
        self.fraud_guard = FraudExecutionGuard(db)
        self.confirmation = TransferConfirmationService(db)

    # --------------------------------------------------
    # Transactional audit logging
    # --------------------------------------------------

    def _record_execution_audit(
        self,
        transaction,
        request_id: UUID | None,
        confirmation_id: UUID,
    ) -> None:

        audit = AuditLog(
            user_id=transaction.initiated_by,
            transaction_id=transaction.id,
            request_id=request_id,
            action="TRANSFER_COMPLETED",
            entity_type="TRANSACTION",
            entity_id=transaction.id,
            event_details={
                "category": "FUND_TRANSFER",
                "amount": str(transaction.amount),
                "currency": transaction.currency,
                "confirmation_id": str(confirmation_id),
                "confirmation_verified": True,
            },
        )

        self.db.add(audit)
        self.db.flush()

    # --------------------------------------------------
    # Internal atomic execution
    # --------------------------------------------------

    def execute_approved(
        self,
        user_id: UUID,
        transaction_id: UUID,
        *,
        request_id: UUID | None = None
    ) -> TransactionResponse:

        if self.db.in_transaction():

            raise RuntimeError(
                "Transfer execution requires "
                "a clean database session."
            )

        with self.db.begin():

            # 1. Lock and validate initiating customer.

            self.validation._validate_customer(
                user_id,
                for_update=True
            )

            # 2. Lock customer-owned transaction.

            transaction = (
                self.transactions.get_by_id_and_user_id(
                    transaction_id=transaction_id,
                    user_id=user_id,
                    for_update=True
                )
            )

            if transaction is None:

                raise NotFoundException(
                    "Transaction not found."
                )

            # 3. Prevent repeated financial execution.

            if transaction.status == (
                TransactionStatus.COMPLETED.value
            ):

                return TransactionResponse.model_validate(
                    transaction
                )

            if not TransactionStateMachine.can_execute(
                transaction.status
            ):

                raise ConflictException(
                    "Transaction is not approved "
                    "for execution."
                )
                
            # Mandatory customer confirmation protection.

            confirmation_evidence = (
                self.confirmation.verify_consumed_in_transaction(
                    user_id=user_id,
                    transaction_id=transaction_id,
                )
            )
            
            # Mandatory fraud execution protection.
            self.fraud_guard.validate(transaction)

            # 4. Reconstruct request from persisted data.

            request = TransferRequest(
                source_account_id=(
                    transaction.source_account_id
                ),
                beneficiary_id=transaction.beneficiary_id,
                amount=transaction.amount,
                idempotency_key=(
                    transaction.idempotency_key
                ),
                description=transaction.description
            )

            # 5. Revalidate and lock financial resources.

            validated = self.validation.validate(
                user_id=user_id,
                request=request,
                for_update=True
            )

            if (
                validated.destination_account_id
                != transaction.destination_account_id
                or validated.currency
                != transaction.currency
            ):

                raise ConflictException(
                    "Transaction details no longer match."
                )

            # 6. Retrieve already locked account rows.

            source = self.accounts.get_by_id(
                validated.source_account_id
            )

            destination = self.accounts.get_by_id(
                validated.destination_account_id
            )

            if source is None or destination is None:

                raise RuntimeError(
                    "Validated account is missing."
                )

            # 7. Apply exact Decimal arithmetic.

            source.balance -= validated.amount

            destination.balance += validated.amount

            self.db.flush()

            # 8. Mark transaction as completed.

            transaction = self.transactions.update_status(
                transaction_id=transaction.id,
                target_status=TransactionStatus.COMPLETED
            )

            # 9. Record audit event in same transaction.

            self._record_execution_audit(
                transaction,
                request_id,
                confirmation_id=confirmation_evidence.confirmation_id,
            )

            response = (
                TransactionResponse.model_validate(
                    transaction
                )
            )

        # Commit succeeds before returning response.

        return response