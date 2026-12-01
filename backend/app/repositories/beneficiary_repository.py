from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Beneficiary


class BeneficiaryRepository:

    def __init__(self, db: Session):
        self.db = db

    # Create beneficiary

    def create(
        self,
        *,
        user_id: UUID,
        account_id: UUID,
        nickname: str
    ) -> Beneficiary:

        beneficiary = Beneficiary(
            user_id=user_id,
            account_id=account_id,
            nickname=nickname,
            is_active=True
        )

        self.db.add(beneficiary)
        self.db.flush()

        return beneficiary

    # Ownership-aware retrieval

    def get_by_id_and_user_id(
        self,
        beneficiary_id: UUID,
        user_id: UUID,
        *,
        active_only: bool = True,
        for_update: bool = False
    ) -> Beneficiary | None:

        statement = select(Beneficiary).where(
            Beneficiary.id == beneficiary_id,
            Beneficiary.user_id == user_id
        )

        if active_only:
            statement = statement.where(
                Beneficiary.is_active.is_(True)
            )

        if for_update:
            statement = statement.with_for_update()

        statement = statement.execution_options(
            populate_existing=True
        )

        return self.db.scalar(statement)

    # Find existing beneficiary, including inactive records

    def get_by_user_and_account(
        self,
        user_id: UUID,
        account_id: UUID,
        *,
        for_update: bool = False
    ) -> Beneficiary | None:

        statement = select(Beneficiary).where(
            Beneficiary.user_id == user_id,
            Beneficiary.account_id == account_id
        )

        if for_update:
            statement = statement.with_for_update()

        statement = statement.execution_options(
            populate_existing=True
        )

        return self.db.scalar(statement)

    # List active beneficiaries

    def list_active_by_user_id(
        self,
        user_id: UUID
    ) -> list[Beneficiary]:

        statement = (
            select(Beneficiary)
            .where(
                Beneficiary.user_id == user_id,
                Beneficiary.is_active.is_(True)
            )
            .order_by(
                Beneficiary.created_at.asc(),
                Beneficiary.id.asc()
            )
            .execution_options(
                populate_existing=True
            )
        )

        return list(
            self.db.scalars(statement).all()
        )

    # Update nickname

    def update_nickname(
        self,
        beneficiary: Beneficiary,
        nickname: str
    ) -> Beneficiary:

        beneficiary.nickname = nickname

        self.db.flush()

        return beneficiary

    # Soft deletion

    def deactivate(
        self,
        beneficiary: Beneficiary
    ) -> Beneficiary:

        beneficiary.is_active = False

        self.db.flush()

        return beneficiary

    # Reactivate existing beneficiary

    def reactivate(
        self,
        beneficiary: Beneficiary,
        *,
        nickname: str
    ) -> Beneficiary:

        beneficiary.nickname = nickname
        beneficiary.is_active = True

        self.db.flush()

        return beneficiary