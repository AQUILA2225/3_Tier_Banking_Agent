from uuid import UUID

from sqlalchemy import select, exists
from sqlalchemy.orm import Session

from app.models import Account


class AccountRepository:

    def __init__(self, db: Session):

        self.db = db

    # --------------------------------------------------
    # Retrieve account by ID
    # --------------------------------------------------

    def get_by_id(
        self,
        account_id: UUID,
        *,
        for_update: bool = False
    ) -> Account | None:

        statement = select(Account).where(
            Account.id == account_id
        )

        if for_update:

            statement = statement.with_for_update()

        statement = statement.execution_options(
            populate_existing=True
        )

        return self.db.scalar(statement)

    # --------------------------------------------------
    # Retrieve account by account number
    # --------------------------------------------------

    def get_by_account_number(
        self,
        account_number: str,
        *,
        for_update: bool = False
    ) -> Account | None:

        statement = select(Account).where(
            Account.account_number == account_number
        )

        if for_update:

            statement = statement.with_for_update()

        statement = statement.execution_options(
            populate_existing=True
        )

        return self.db.scalar(statement)

    # --------------------------------------------------
    # Retrieve all accounts belonging to a customer
    # --------------------------------------------------

    def list_by_user_id(
        self,
        user_id: UUID
    ) -> list[Account]:

        statement = (
            select(Account)
            .where(
                Account.user_id == user_id
            )
            .order_by(
                Account.created_at.asc(),
                Account.id.asc()
            )
            .execution_options(
                populate_existing=True
            )
        )

        return list(
            self.db.scalars(statement).all()
        )

    # --------------------------------------------------
    # Retrieve account with ownership validation
    # --------------------------------------------------

    def get_by_id_and_user_id(
        self,
        account_id: UUID,
        user_id: UUID,
        *,
        for_update: bool = False
    ) -> Account | None:

        statement = select(Account).where(
            Account.id == account_id,
            Account.user_id == user_id
        )

        if for_update:

            statement = statement.with_for_update()

        statement = statement.execution_options(
            populate_existing=True
        )

        return self.db.scalar(statement)

    # --------------------------------------------------
    # Check account number existence
    # --------------------------------------------------

    def exists_by_account_number(
        self,
        account_number: str
    ) -> bool:

        statement = select(
            exists().where(
                Account.account_number == account_number
            )
        )

        return bool(
            self.db.scalar(statement)
        )