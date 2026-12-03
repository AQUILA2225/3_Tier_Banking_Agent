from uuid import UUID

from sqlalchemy import func, select, true
from sqlalchemy.orm import Session, aliased

from app.core.exceptions import (
    BadRequestException,
    NotFoundException
)

from app.models import Transaction

from app.repositories.transaction_repository import (
    TransactionRepository
)

from app.schemas.transaction import (
    TransactionResponse,
    TransactionListResponse
)

from app.services.transfer_validation_service import (
    TransferValidationService
)


class TransactionHistoryService:

    def __init__(self, db: Session):

        self.db = db
        self.transactions = TransactionRepository(db)
        self.validation = TransferValidationService(db)

    # --------------------------------------------------
    # Transaction boundary validation
    # --------------------------------------------------

    def _require_clean_session(self) -> None:

        if self.db.in_transaction():

            raise RuntimeError(
                "Transaction history service requires "
                "a clean database session."
            )

    # --------------------------------------------------
    # Pagination validation
    # --------------------------------------------------

    @staticmethod
    def _validate_pagination(
        limit: int,
        offset: int
    ) -> None:

        if type(limit) is not int or not 1 <= limit <= 100:

            raise BadRequestException(
                "Invalid transaction page limit."
            )

        if (
            type(offset) is not int
            or not 0 <= offset <= 2147483647
        ):

            raise BadRequestException(
                "Invalid transaction page offset."
            )

    # --------------------------------------------------
    # Customer transaction history
    # --------------------------------------------------

    def list_transactions(
        self,
        user_id: UUID,
        *,
        limit: int = 20,
        offset: int = 0
    ) -> TransactionListResponse:

        self._require_clean_session()

        self._validate_pagination(
            limit,
            offset
        )

        with self.db.begin():

            self.validation._validate_customer(
                user_id,
                for_update=False
            )

            # Count only customer-owned transactions.

            total_query = (
                select(
                    func.count(Transaction.id).label(
                        "total"
                    )
                )
                .where(
                    Transaction.initiated_by == user_id
                )
                .subquery("transaction_total")
            )

            # Retrieve the requested page.

            page_query = (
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
                .subquery("transaction_page")
            )

            page_transaction = aliased(
                Transaction,
                page_query
            )

            # Retrieve count and page using one SQL
            # statement and one database snapshot.
            #
            # LEFT JOIN preserves the total count
            # even when the requested page is empty.

            statement = (
                select(
                    total_query.c.total,
                    page_transaction
                )
                .select_from(total_query)
                .outerjoin(
                    page_transaction,
                    true()
                )
                .order_by(
                    page_transaction.created_at.desc(),
                    page_transaction.id.desc()
                )
                .execution_options(
                    populate_existing=True
                )
            )

            rows = self.db.execute(
                statement
            ).all()

            total = int(rows[0][0])

            transactions = tuple(
                TransactionResponse.model_validate(
                    transaction
                )
                for _, transaction in rows
                if transaction is not None
            )

            response = TransactionListResponse(
                transactions=transactions,
                total=total,
                limit=limit,
                offset=offset
            )

        return response

    # --------------------------------------------------
    # Customer-owned transaction details and status
    # --------------------------------------------------

    def get_transaction(
        self,
        user_id: UUID,
        transaction_id: UUID
    ) -> TransactionResponse:

        self._require_clean_session()

        with self.db.begin():

            self.validation._validate_customer(
                user_id,
                for_update=False
            )

            transaction = (
                self.transactions.get_by_id_and_user_id(
                    transaction_id=transaction_id,
                    user_id=user_id
                )
            )

            if transaction is None:

                raise NotFoundException(
                    "Transaction not found."
                )

            response = (
                TransactionResponse.model_validate(
                    transaction
                )
            )

        return response