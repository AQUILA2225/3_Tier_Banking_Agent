
from dataclasses import dataclass
from decimal import Decimal
from uuid import UUID

from sqlalchemy.orm import Session

from app.core.exceptions import (
    BadRequestException,
    ForbiddenException,
    NotFoundException,
    UnauthorizedException
)

from app.core.security import DISABLED_PASSWORD_HASH

from app.models import (
    Account,
    AccountStatus,
    Beneficiary,
    User,
    UserRole
)

from app.repositories.account_repository import (
    AccountRepository
)

from app.repositories.beneficiary_repository import (
    BeneficiaryRepository
)

from app.repositories.user_repository import (
    UserRepository
)

from app.schemas.transaction import (
    TransferRequest,
    MAX_TRANSFER_AMOUNT
)


# --------------------------------------------------
# Validated transfer context
# --------------------------------------------------

@dataclass(frozen=True, slots=True)
class ValidatedTransfer:

    user_id: UUID

    source_account_id: UUID

    destination_account_id: UUID

    beneficiary_id: UUID

    amount: Decimal

    currency: str


# --------------------------------------------------
# Transfer validation service
# --------------------------------------------------

class TransferValidationService:

    def __init__(self, db: Session):

        self.db = db

        self.users = UserRepository(db)

        self.accounts = AccountRepository(db)

        self.beneficiaries = BeneficiaryRepository(db)

    # --------------------------------------------------
    # Customer validation
    # --------------------------------------------------

    def _validate_customer(
        self,
        user_id: UUID,
        *,
        for_update: bool
    ) -> User:

        user = self.users.get_by_id(
            user_id,
            for_update=for_update
        )

        if (
            user is None
            or not user.is_active
            or user.password_hash == DISABLED_PASSWORD_HASH
        ):

            raise UnauthorizedException(
                "Invalid or inactive customer."
            )

        if user.role != UserRole.CUSTOMER.value:

            raise ForbiddenException(
                "Only customers can initiate transfers."
            )

        return user

    # --------------------------------------------------
    # Beneficiary validation
    # --------------------------------------------------

    def _validate_beneficiary(
        self,
        user_id: UUID,
        beneficiary_id: UUID,
        *,
        for_update: bool
    ) -> Beneficiary:

        beneficiary = (
            self.beneficiaries.get_by_id_and_user_id(
                beneficiary_id=beneficiary_id,
                user_id=user_id,
                active_only=True,
                for_update=for_update
            )
        )

        if beneficiary is None:

            raise NotFoundException(
                "Beneficiary not found."
            )

        return beneficiary

    # --------------------------------------------------
    # Retrieve accounts in deterministic order
    # --------------------------------------------------

    def _get_accounts(
        self,
        source_account_id: UUID,
        destination_account_id: UUID,
        *,
        for_update: bool
    ) -> tuple[Account, Account]:

        account_ids = sorted({
            source_account_id,
            destination_account_id
        })

        accounts: dict[UUID, Account | None] = {}

        for account_id in account_ids:

            accounts[account_id] = (
                self.accounts.get_by_id(
                    account_id,
                    for_update=for_update
                )
            )

        source = accounts[source_account_id]

        destination = accounts[destination_account_id]

        if source is None:

            raise NotFoundException(
                "Source account not found."
            )

        if destination is None:

            raise NotFoundException(
                "Destination account not found."
            )

        return source, destination

    # --------------------------------------------------
    # Account business rules
    # --------------------------------------------------

    @staticmethod
    def _validate_accounts(
        user_id: UUID,
        source: Account,
        destination: Account,
        amount: Decimal
    ) -> None:

        if source.user_id != user_id:

            raise NotFoundException(
                "Source account not found."
            )

        if (
            source.id == destination.id
            or destination.user_id == user_id
        ):

            raise BadRequestException(
                "Transfers to your own accounts "
                "are not permitted."
            )

        if source.status != AccountStatus.ACTIVE.value:

            raise BadRequestException(
                "Source account is not active."
            )

        if destination.status != AccountStatus.ACTIVE.value:

            raise BadRequestException(
                "Destination account is not active."
            )

        if (
            source.currency != "INR"
            or destination.currency != "INR"
        ):

            raise BadRequestException(
                "Unsupported transfer currency."
            )

        if source.balance < amount:

            raise BadRequestException(
                "Insufficient account balance."
            )

        if (
            destination.balance
            > MAX_TRANSFER_AMOUNT - amount
        ):

            raise BadRequestException(
                "Destination balance capacity exceeded."
            )

    # --------------------------------------------------
    # Public validation method
    # --------------------------------------------------

    def validate(
        self,
        user_id: UUID,
        request: TransferRequest,
        *,
        for_update: bool = False
    ) -> ValidatedTransfer:

        if not self.db.in_transaction():

            raise RuntimeError(
                "Transfer validation requires "
                "an active database transaction."
            )

        # 1. Validate initiating customer.

        self._validate_customer(
            user_id,
            for_update=for_update
        )

        # 2. Check source account ownership before
        # resolving or locking destination accounts.

        source = self.accounts.get_by_id_and_user_id(
            account_id=request.source_account_id,
            user_id=user_id
        )

        if source is None:

            raise NotFoundException(
                "Source account not found."
            )

        # 3. Resolve beneficiary without acquiring
        # a row lock.

        beneficiary = self._validate_beneficiary(
            user_id,
            request.beneficiary_id,
            for_update=False
        )

        destination_account_id = beneficiary.account_id

        # 4. Retrieve accounts in deterministic UUID
        # order and acquire locks when requested.

        source, destination = self._get_accounts(
            source_account_id=request.source_account_id,
            destination_account_id=destination_account_id,
            for_update=for_update
        )

        # 5. Lock and revalidate beneficiary only
        # after acquiring account locks.

        if for_update:

            beneficiary = self._validate_beneficiary(
                user_id,
                request.beneficiary_id,
                for_update=True
            )

            if beneficiary.account_id != destination.id:

                raise BadRequestException(
                    "Beneficiary destination has changed."
                )

        # 6. Validate account business rules using
        # the retrieved account records.

        self._validate_accounts(
            user_id,
            source,
            destination,
            request.amount
        )

        # 7. Return validated transfer context.

        return ValidatedTransfer(
            user_id=user_id,
            source_account_id=source.id,
            destination_account_id=destination.id,
            beneficiary_id=beneficiary.id,
            amount=request.amount,
            currency="INR"
        )
