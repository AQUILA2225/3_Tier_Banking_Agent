from uuid import UUID

from sqlalchemy.orm import Session

from app.core.exceptions import NotFoundException

from app.models import Account

from app.repositories.account_repository import (
    AccountRepository
)

from app.schemas.account import (
    AccountResponse,
    AccountBalanceResponse,
    AccountListResponse
)


class AccountService:

    def __init__(self, db: Session):

        self.db = db

        self.accounts = AccountRepository(db)

    # --------------------------------------------------
    # Internal ownership validation
    # --------------------------------------------------

    def _get_owned_account(
        self,
        user_id: UUID,
        account_id: UUID
    ) -> Account:

        account = self.accounts.get_by_id_and_user_id(
            account_id=account_id,
            user_id=user_id
        )

        if account is None:

            raise NotFoundException(
                "Account not found."
            )

        return account

    # --------------------------------------------------
    # List customer accounts
    # --------------------------------------------------

    def list_accounts(
        self,
        user_id: UUID
    ) -> AccountListResponse:

        with self.db.begin():

            accounts = self.accounts.list_by_user_id(
                user_id
            )

            response = AccountListResponse(
                accounts=tuple(
                    AccountResponse.model_validate(account)
                    for account in accounts
                )
            )

        return response

    # --------------------------------------------------
    # Retrieve individual account
    # --------------------------------------------------

    def get_account(
        self,
        user_id: UUID,
        account_id: UUID
    ) -> AccountResponse:

        with self.db.begin():

            account = self._get_owned_account(
                user_id=user_id,
                account_id=account_id
            )

            response = AccountResponse.model_validate(
                account
            )

        return response

    # --------------------------------------------------
    # Retrieve account balance
    # --------------------------------------------------

    def get_balance(
        self,
        user_id: UUID,
        account_id: UUID
    ) -> AccountBalanceResponse:

        with self.db.begin():

            account = self._get_owned_account(
                user_id=user_id,
                account_id=account_id
            )

            response = AccountBalanceResponse.model_validate(
                account
            )

        return response