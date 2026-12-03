from datetime import datetime, timezone
from decimal import Decimal
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import Transaction, TransactionStatus

from app.workflows.transaction_states import (
    TransactionStateMachine
)
class TransactionRepository:

    def __init__(self, db: Session):

        self.db = db

    # --------------------------------------------------
    # Create transaction
    # --------------------------------------------------

    def create(
        self,
        *,
        initiated_by: UUID,
        source_account_id: UUID,
        destination_account_id: UUID,
        beneficiary_id: UUID,
        amount: Decimal,
        idempotency_key: UUID,
        description: str | None = None
    ) -> Transaction:

        transaction = Transaction(
            initiated_by=initiated_by,
            source_account_id=source_account_id,
            destination_account_id=destination_account_id,
            beneficiary_id=beneficiary_id,
            amount=amount,
            currency="INR",
            status=TransactionStatus.PENDING.value,
            idempotency_key=idempotency_key,
            description=description
        )

        self.db.add(transaction)
        self.db.flush()

        return transaction

    # --------------------------------------------------
    # Retrieve transaction by ID
    # --------------------------------------------------

    def get_by_id(
        self,
        transaction_id: UUID,
        *,
        for_update: bool = False
    ) -> Transaction | None:

        statement = select(Transaction).where(
            Transaction.id == transaction_id
        )

        if for_update:
            statement = statement.with_for_update()

        return self.db.scalar(
            statement.execution_options(
                populate_existing=True
            )
        )

    # --------------------------------------------------
    # Ownership-aware transaction retrieval
    # --------------------------------------------------

    def get_by_id_and_user_id(
        self,
        transaction_id: UUID,
        user_id: UUID,
        *,
        for_update: bool = False
    ) -> Transaction | None:

        statement = select(Transaction).where(
            Transaction.id == transaction_id,
            Transaction.initiated_by == user_id
        )

        if for_update:
            statement = statement.with_for_update()

        return self.db.scalar(
            statement.execution_options(
                populate_existing=True
            )
        )

    # --------------------------------------------------
    # Idempotency key lookup
    # --------------------------------------------------

    def get_by_idempotency_key(
        self,
        user_id: UUID,
        idempotency_key: UUID,
        *,
        for_update: bool = False
    ) -> Transaction | None:

        statement = select(Transaction).where(
            Transaction.initiated_by == user_id,
            Transaction.idempotency_key == idempotency_key
        )

        if for_update:
            statement = statement.with_for_update()

        return self.db.scalar(
            statement.execution_options(
                populate_existing=True
            )
        )

    # --------------------------------------------------
    # Paginated transaction history
    # --------------------------------------------------

    def list_by_user_id(
        self,
        user_id: UUID,
        *,
        limit: int = 20,
        offset: int = 0
    ) -> list[Transaction]:

        if not 1 <= limit <= 100:
            raise ValueError("Invalid transaction page limit.")

        if offset < 0:
            raise ValueError("Invalid transaction page offset.")

        statement = (
            select(Transaction)
            .where(
                Transaction.initiated_by == user_id
            )
            .order_by(
                Transaction.created_at.desc(),
                Transaction.id.desc()
            )
            .limit(limit)
            .offset(offset)
            .execution_options(
                populate_existing=True
            )
        )

        return list(
            self.db.scalars(statement).all()
        )

    # --------------------------------------------------
    # Count customer transactions
    # --------------------------------------------------

    def count_by_user_id(
        self,
        user_id: UUID
    ) -> int:

        statement = (
            select(func.count(Transaction.id))
            .where(
                Transaction.initiated_by == user_id
            )
        )

        return int(
            self.db.scalar(statement) or 0
        )

    
    # --------------------------------------------------
    # Controlled transaction status update
    # --------------------------------------------------

    def update_status(
        self,
        transaction_id: UUID,
        target_status: TransactionStatus | str,
        *,
        failure_code: str | None = None
    ) -> Transaction:

        transaction = self.get_by_id(
            transaction_id,
            for_update=True
        )

        if transaction is None:

            from app.core.exceptions import NotFoundException

            raise NotFoundException(
                "Transaction not found."
            )

        target = (
            TransactionStateMachine.validate_transition(
                transaction.status,
                target_status
            )
        )

        if target == TransactionStatus.FAILED:

            if (
                not isinstance(failure_code, str)
                or not failure_code.strip()
            ):
                raise ValueError(
                    "Failure code is required."
                )

        elif failure_code is not None:

            raise ValueError(
                "Failure code is only permitted "
                "for failed transactions."
            )

        # Update transaction status and failure code.

        transaction.status = target.value
        transaction.failure_code = failure_code

        # Maintain completion timestamp consistency.

        if target == TransactionStatus.COMPLETED:

            transaction.completed_at = datetime.now(
                timezone.utc
            )

        else:

            transaction.completed_at = None

        # Flush all changes together.

        self.db.flush()

        return transaction
