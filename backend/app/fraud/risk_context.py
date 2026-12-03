from datetime import datetime, timedelta, timezone
from uuid import UUID

from sqlalchemy import and_, func, select
from sqlalchemy.orm import Session

from app.core.exceptions import (
    BadRequestException,
    NotFoundException
)

from app.fraud.risk_config import (
    RiskConfig,
    DEFAULT_RISK_CONFIG
)

from app.models import (
    Account,
    Beneficiary,
    Transaction,
    TransactionStatus
)

from app.repositories.transaction_repository import (
    TransactionRepository
)

from app.schemas.fraud import RiskContext


class RiskContextBuilder:

    def __init__(
        self,
        db: Session,
        config: RiskConfig = DEFAULT_RISK_CONFIG
    ):

        self.db = db
        self.config = config

        self.transactions = TransactionRepository(db)

    # --------------------------------------------------
    # Timestamp normalization
    # --------------------------------------------------

    @staticmethod
    def _normalize_timestamp(
        value: datetime
    ) -> datetime:

        if value.utcoffset() is None:

            raise ValueError(
                "Risk evaluation requires timezone-aware timestamps."
            )

        return value.astimezone(timezone.utc)

    # --------------------------------------------------
    # Retrieve source account
    # --------------------------------------------------

    def _get_source_account(
        self,
        transaction: Transaction
    ) -> Account:

        statement = select(Account).where(
            Account.id == transaction.source_account_id,
            Account.user_id == transaction.initiated_by
        ).execution_options(
            populate_existing=True
        )

        account = self.db.scalars(
            statement
        ).one_or_none()

        if account is None:

            raise NotFoundException(
                "Source account not found."
            )

        return account

    # --------------------------------------------------
    # Retrieve beneficiary
    # --------------------------------------------------

    def _get_beneficiary(
        self,
        transaction: Transaction
    ) -> Beneficiary:

        statement = select(Beneficiary).where(
            Beneficiary.id == transaction.beneficiary_id,
            Beneficiary.user_id == transaction.initiated_by,
            Beneficiary.account_id
            == transaction.destination_account_id
        ).execution_options(
            populate_existing=True
        )

        beneficiary = self.db.scalars(
            statement
        ).one_or_none()

        if beneficiary is None:

            raise NotFoundException(
                "Beneficiary not found."
            )

        return beneficiary

    # --------------------------------------------------
    # Build validated risk context
    # --------------------------------------------------

    def build(
        self,
        *,
        user_id: UUID,
        transaction_id: UUID,
        evaluated_at: datetime | None = None
    ) -> RiskContext:

        if not self.db.in_transaction():

            raise RuntimeError(
                "Risk context builder requires "
                "an active database transaction."
            )

        evaluation_time = self._normalize_timestamp(
            evaluated_at
            if evaluated_at is not None
            else datetime.now(timezone.utc)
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

        if (
            self._normalize_timestamp(
                transaction.created_at
            )
            > evaluation_time
        ):

            raise BadRequestException(
                "Transaction creation cannot be in the future."
            )

        source = self._get_source_account(
            transaction
        )

        beneficiary = self._get_beneficiary(
            transaction
        )

        # Calculate configured time boundaries.

        velocity_start = (
            evaluation_time
            - timedelta(
                minutes=self.config.velocity_window_minutes
            )
        )

        daily_start = (
            evaluation_time
            - timedelta(
                hours=self.config.daily_window_hours
            )
        )

        history_start = (
            evaluation_time
            - timedelta(
                days=self.config.history_window_days
            )
        )

        failed_start = (
            evaluation_time
            - timedelta(
                hours=self.config.failed_transfer_window_hours
            )
        )

        # Completed transaction conditions.

        completed_condition = and_(
            Transaction.status
            == TransactionStatus.COMPLETED.value,
            Transaction.completed_at <= evaluation_time
        )

        historical_condition = and_(
            completed_condition,
            Transaction.completed_at >= history_start
        )

        # Calculate all historical metrics using
        # one PostgreSQL aggregate query.

        statement = select(

            func.count(Transaction.id).filter(
                Transaction.created_at >= velocity_start
            ).label("recent_attempt_count"),

            func.count(Transaction.id).filter(
                Transaction.created_at >= daily_start
            ).label("daily_attempt_count"),

            func.count(Transaction.id).filter(
                Transaction.status
                == TransactionStatus.FAILED.value,
                Transaction.updated_at >= failed_start,
                Transaction.updated_at <= evaluation_time
            ).label("failed_attempt_count"),

            func.count(Transaction.id).filter(
                historical_condition
            ).label("historical_completed_count"),

            func.avg(Transaction.amount).filter(
                historical_condition
            ).label("historical_average_amount"),

            func.count(Transaction.id).filter(
                completed_condition,
                Transaction.destination_account_id
                == transaction.destination_account_id
            ).label("previous_recipient_count")

        ).where(

            Transaction.initiated_by == user_id,

            Transaction.id != transaction.id,

            Transaction.created_at <= evaluation_time,

            Transaction.currency == transaction.currency
        )

        metrics = self.db.execute(
            statement
        ).one()

        return RiskContext(
            transaction_id=transaction.id,
            user_id=user_id,
            source_account_id=transaction.source_account_id,
            destination_account_id=transaction.destination_account_id,
            beneficiary_id=transaction.beneficiary_id,
            amount=transaction.amount,
            source_balance=source.balance,
            beneficiary_created_at=self._normalize_timestamp(
                beneficiary.created_at
            ),
            evaluated_at=evaluation_time,
            recent_attempt_count=metrics.recent_attempt_count,
            daily_attempt_count=metrics.daily_attempt_count,
            failed_attempt_count=metrics.failed_attempt_count,
            historical_completed_count=(
                metrics.historical_completed_count
            ),
            historical_average_amount=(
                metrics.historical_average_amount
            ),
            has_previous_completed_transfer=(
                metrics.previous_recipient_count > 0
            )
        )