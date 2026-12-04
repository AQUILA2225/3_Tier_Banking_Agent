from uuid import UUID

from sqlalchemy.orm import Session

from app.core.exceptions import (
    BadRequestException,
    ConflictException,
    ForbiddenException,
    NotFoundException,
    UnauthorizedException,
    ServiceUnavailableException,
)

from app.models import (
    AuditLog,
    Transaction,
    TransactionStatus
)

from app.repositories.transaction_repository import (
    TransactionRepository
)

from app.schemas.transaction import (
    TransferRequest,
    TransactionResponse
)

from app.services.transfer_idempotency_service import (
    IdempotencyResult,
    TransferIdempotencyService
)

from app.services.transfer_execution_service import (
    TransferExecutionService
)

from app.services.transfer_validation_service import (
    TransferValidationService
)
from app.workflows.transfer_workflow import (
    TransferWorkflow,
    TransactionGuardrailRejected,
)
from app.services.guardrail_audit_service import (
    GuardrailAuditError,
    GuardrailAuditService,
)
from app.services.transfer_confirmation_service import (
    TransferConfirmationService,
)

from app.schemas.confirmation import ConfirmationEvidence
class TransferService:

    def __init__(self, db: Session):

        self.db = db
        self.transactions = TransactionRepository(db)
        self.idempotency = TransferIdempotencyService(db)
        self.execution = TransferExecutionService(db)
        self.validation = TransferValidationService(db)
        self.workflow = TransferWorkflow(db)
        self.confirmation = TransferConfirmationService(db)

    # --------------------------------------------------
    # Transaction boundary validation
    # --------------------------------------------------

    def _require_clean_session(self) -> None:

        if self.db.in_transaction():

            raise RuntimeError(
                "Transfer service requires "
                "a clean database session."
            )

    # --------------------------------------------------
    # Transactional audit logging
    # --------------------------------------------------

    def _record_audit(
        self,
        transaction: TransactionResponse,
        user_id: UUID,
        action: str,
        request_id: UUID | None = None,
        failure_code: str | None = None
    ) -> None:

        event_details = {
            "category": "FUND_TRANSFER",
            "amount": str(transaction.amount),
            "currency": transaction.currency
        }

        if failure_code is not None:

            event_details["failure_code"] = failure_code

        audit = AuditLog(
            user_id=user_id,
            transaction_id=transaction.id,
            request_id=request_id,
            action=action,
            entity_type="TRANSACTION",
            entity_id=transaction.id,
            event_details=event_details
        )

        self.db.add(audit)
        self.db.flush()

    # --------------------------------------------------
    # Initiate a transfer
    # --------------------------------------------------

    def initiate_transfer(
        self,
        user_id: UUID,
        request: TransferRequest,
        *,
        request_id: UUID | None = None
    ) -> IdempotencyResult:
        
        self._require_clean_session()

        with self.db.begin():

            result = self.idempotency.create_or_get(
                user_id=user_id,
                request=request
            )
            
            # Preserve existing idempotency behavior.
            
            if not result.created:
                return result

            self._record_audit(
                    transaction=result.transaction,
                    user_id=user_id,
                    action="TRANSFER_INITIATED",
                    request_id=request_id
                )

            # Perform fraud assessment and review routing.

            transaction = self.workflow.process_pending_transfer(
                user_id=user_id,
                transaction_id=result.transaction.id,
                request_id=request_id
            )
            
            # Issue confirmation in the same transaction.
            self.confirmation.issue_in_transaction(
                user_id=user_id,
                transaction_id=transaction.id,
            )
            
            return IdempotencyResult(
                transaction=transaction,
                created=True
            )

    # --------------------------------------------------
    # Internal execution failure handling
    # --------------------------------------------------

    def _mark_execution_failed(
        self,
        user_id: UUID,
        transaction_id: UUID,
        *,
        request_id: UUID | None = None
    ) -> TransactionResponse:

        self._require_clean_session()

        with self.db.begin():

            self.validation._validate_customer(
                user_id,
                for_update=True
            )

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

            # Another execution attempt may have
            # completed or failed the transaction.

            if transaction.status != (
                TransactionStatus.APPROVED.value
            ):

                return TransactionResponse.model_validate(
                    transaction
                )

            # Recheck business rules while holding locks.
            # Do not mark FAILED using stale validation.

            request = TransferRequest(
                source_account_id=transaction.source_account_id,
                beneficiary_id=transaction.beneficiary_id,
                amount=transaction.amount,
                idempotency_key=transaction.idempotency_key,
                description=transaction.description
            )

            try:

                self.validation.validate(
                    user_id=user_id,
                    request=request,
                    for_update=True
                )

            except (
                BadRequestException,
                NotFoundException
            ):

                failure_code = "VALIDATION_FAILED"

            else:

                # The original failure condition
                # no longer exists.

                return TransactionResponse.model_validate(
                    transaction
                )

            transaction = self.transactions.update_status(
                transaction_id=transaction_id,
                target_status=TransactionStatus.FAILED,
                failure_code=failure_code
            )

            response = TransactionResponse.model_validate(
                transaction
            )

            self._record_audit(
                transaction=response,
                user_id=user_id,
                action="TRANSFER_FAILED",
                request_id=request_id,
                failure_code=failure_code
            )

        return response

    # --------------------------------------------------
    # Internal approved transfer execution
    # --------------------------------------------------

    def _execute_approved_transfer(
        self,
        user_id: UUID,
        transaction_id: UUID,
        *,
        request_id: UUID | None = None
    ) -> TransactionResponse:

        self._require_clean_session()

        try:

            return self.execution.execute_approved(
                user_id=user_id,
                transaction_id=transaction_id,
                request_id=request_id
            )

        except BadRequestException:

            # The execution transaction has rolled back.
            # Revalidate before recording a final failure.

            result = self._mark_execution_failed(
                user_id=user_id,
                transaction_id=transaction_id,
                request_id=request_id
            )

            if result.status in (
                TransactionStatus.FAILED,
                TransactionStatus.COMPLETED
            ):

                return result

            raise
        
    def issue_confirmation(
        self,
        user_id: UUID,
        transaction_id: UUID,
    ) -> ConfirmationEvidence:

        return self.confirmation.issue_confirmation(
            user_id=user_id,
            transaction_id=transaction_id,
        )
        
    def confirm_transfer(
        self,
        user_id: UUID,
        transaction_id: UUID,
        confirmation_id: UUID,
        *,
        request_id: UUID | None = None,
    ) -> TransactionResponse:

        self._require_clean_session()

        try:
            with self.db.begin():
                response = self.workflow.confirm_pending_transfer(
                    user_id=user_id,
                    transaction_id=transaction_id,
                    confirmation_id=confirmation_id,
                    request_id=request_id,
                )

        except TransactionGuardrailRejected as exc:
            # The context manager has rolled back and released locks.
            try:
                GuardrailAuditService.record_independent(exc.record)
            except GuardrailAuditError:
                raise ServiceUnavailableException() from None

            raise ConflictException(
                "Transaction safety validation failed."
            ) from None

        except GuardrailAuditError:
            raise ServiceUnavailableException() from None

        return response