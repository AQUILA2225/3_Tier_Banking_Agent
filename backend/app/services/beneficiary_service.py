from uuid import UUID

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.exceptions import (
    BadRequestException,
    ConflictException,
    NotFoundException
)

from app.models import (
    Account,
    AccountStatus,
    Beneficiary,
    AuditLog
)

from app.repositories.account_repository import AccountRepository
from app.repositories.beneficiary_repository import BeneficiaryRepository

from app.schemas.beneficiary import (
    BeneficiaryCreateRequest,
    BeneficiaryUpdateRequest,
    BeneficiaryResponse,
    BeneficiaryListResponse,
    mask_account_number
)


class BeneficiaryService:

    def __init__(self, db: Session):
        self.db = db
        self.accounts = AccountRepository(db)
        self.beneficiaries = BeneficiaryRepository(db)

    # --------------------------------------------------
    # Validate recipient account
    # --------------------------------------------------

    def _validate_recipient(
        self,
        user_id: UUID,
        account_number: str
    ) -> Account:

        account = self.accounts.get_by_account_number(
            account_number,
            for_update=True
        )

        if account is None:
            raise NotFoundException(
                "Recipient account not found."
            )

        if account.user_id == user_id:
            raise BadRequestException(
                "Cannot add your own account as a beneficiary."
            )

        if account.status != AccountStatus.ACTIVE.value:
            raise BadRequestException(
                "Recipient account is not active."
            )

        return account

    # --------------------------------------------------
    # Ownership validation
    # --------------------------------------------------

    def _get_owned_beneficiary(
        self,
        user_id: UUID,
        beneficiary_id: UUID,
        *,
        for_update: bool = False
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
    # Secure response construction
    # --------------------------------------------------

    def _build_response(
        self,
        beneficiary: Beneficiary,
        account: Account | None = None
    ) -> BeneficiaryResponse:

        if account is None:
            account = self.accounts.get_by_id(
                beneficiary.account_id
            )

        if account is None:
            raise RuntimeError(
                "Beneficiary recipient account is missing."
            )

        return BeneficiaryResponse(
            id=beneficiary.id,
            nickname=beneficiary.nickname,
            masked_account_number=mask_account_number(
                account.account_number
            ),
            is_active=beneficiary.is_active,
            created_at=beneficiary.created_at
        )

    # --------------------------------------------------
    # Transactional audit logging
    # --------------------------------------------------

    def _record_audit(
        self,
        beneficiary: Beneficiary,
        action: str,
        request_id: UUID | None = None
    ) -> None:

        audit_log = AuditLog(
            user_id=beneficiary.user_id,
            transaction_id=None,
            request_id=request_id,
            action=action,
            entity_type="BENEFICIARY",
            entity_id=beneficiary.id,
            event_details={
                "category": "BENEFICIARY_MANAGEMENT"
            }
        )

        self.db.add(audit_log)
        self.db.flush()

    # --------------------------------------------------
    # Create or reactivate beneficiary
    # --------------------------------------------------

    def create_beneficiary(
        self,
        user_id: UUID,
        request: BeneficiaryCreateRequest,
        *,
        request_id: UUID | None = None
    ) -> BeneficiaryResponse:

        try:
            with self.db.begin():

                account = self._validate_recipient(
                    user_id,
                    request.account_number
                )

                existing = (
                    self.beneficiaries.get_by_user_and_account(
                        user_id=user_id,
                        account_id=account.id,
                        for_update=True
                    )
                )

                if existing is not None:

                    if existing.is_active:
                        raise ConflictException(
                            "Beneficiary already exists."
                        )

                    beneficiary = self.beneficiaries.reactivate(
                        existing,
                        nickname=request.nickname
                    )

                    action = "BENEFICIARY_REACTIVATED"

                else:

                    beneficiary = self.beneficiaries.create(
                        user_id=user_id,
                        account_id=account.id,
                        nickname=request.nickname
                    )

                    action = "BENEFICIARY_CREATED"

                self._record_audit(
                    beneficiary,
                    action,
                    request_id
                )

                response = self._build_response(
                    beneficiary,
                    account
                )

        except IntegrityError as exc:

            diagnostic = getattr(exc.orig, "diag", None)

            constraint_name = getattr(
                diagnostic,
                "constraint_name",
                None
            )

            table_name = getattr(
                diagnostic,
                "table_name",
                None
            )

            if (
                table_name == "beneficiaries"
                and constraint_name
                and constraint_name.startswith("uq_")
                and getattr(exc.orig, "sqlstate", None) == "23505"
            ):
                raise ConflictException(
                    "Beneficiary already exists."
                ) from None

            raise

        return response

    # --------------------------------------------------
    # List active beneficiaries
    # --------------------------------------------------

    def list_beneficiaries(
        self,
        user_id: UUID
    ) -> BeneficiaryListResponse:

        with self.db.begin():

            beneficiaries = (
                self.beneficiaries.list_active_by_user_id(
                    user_id
                )
            )

            response = BeneficiaryListResponse(
                beneficiaries=tuple(
                    self._build_response(beneficiary)
                    for beneficiary in beneficiaries
                )
            )

        return response

    # --------------------------------------------------
    # Retrieve beneficiary
    # --------------------------------------------------

    def get_beneficiary(
        self,
        user_id: UUID,
        beneficiary_id: UUID
    ) -> BeneficiaryResponse:

        with self.db.begin():

            beneficiary = self._get_owned_beneficiary(
                user_id,
                beneficiary_id
            )

            response = self._build_response(beneficiary)

        return response

    # --------------------------------------------------
    # Update beneficiary nickname
    # --------------------------------------------------

    def update_beneficiary(
        self,
        user_id: UUID,
        beneficiary_id: UUID,
        request: BeneficiaryUpdateRequest,
        *,
        request_id: UUID | None = None
    ) -> BeneficiaryResponse:

        with self.db.begin():

            beneficiary = self._get_owned_beneficiary(
                user_id,
                beneficiary_id,
                for_update=True
            )

            self.beneficiaries.update_nickname(
                beneficiary,
                request.nickname
            )

            self._record_audit(
                beneficiary,
                "BENEFICIARY_UPDATED",
                request_id
            )

            response = self._build_response(beneficiary)

        return response

    # --------------------------------------------------
    # Soft delete beneficiary
    # --------------------------------------------------

    def delete_beneficiary(
        self,
        user_id: UUID,
        beneficiary_id: UUID,
        *,
        request_id: UUID | None = None
    ) -> None:

        with self.db.begin():

            beneficiary = self._get_owned_beneficiary(
                user_id,
                beneficiary_id,
                for_update=True
            )

            self.beneficiaries.deactivate(beneficiary)

            self._record_audit(
                beneficiary,
                "BENEFICIARY_DEACTIVATED",
                request_id
            )