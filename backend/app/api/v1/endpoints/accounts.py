from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Response

from app.api.deps import (
    DatabaseSession,
    require_permissions
)

from app.core.permissions import Permission

from app.core.auth_cookies import disable_auth_caching

from app.models import User

from app.schemas.account import (
    AccountResponse,
    AccountBalanceResponse,
    AccountListResponse
)

from app.services.account_service import AccountService


router = APIRouter(
    prefix="/accounts",
    tags=["Accounts"]
)


AccountReader = Annotated[
    User,
    Depends(
        require_permissions(Permission.ACCOUNT_READ)
    )
]


# --------------------------------------------------
# List customer accounts
# --------------------------------------------------

@router.get(
    "",
    response_model=AccountListResponse
)
def list_accounts(
    current_user: AccountReader,
    db: DatabaseSession,
    response: Response
) -> AccountListResponse:

    disable_auth_caching(response)

    return AccountService(db).list_accounts(
        user_id=current_user.id
    )


# --------------------------------------------------
# Retrieve individual account
# --------------------------------------------------

@router.get(
    "/{account_id}",
    response_model=AccountResponse
)
def get_account(
    account_id: UUID,
    current_user: AccountReader,
    db: DatabaseSession,
    response: Response
) -> AccountResponse:

    disable_auth_caching(response)

    return AccountService(db).get_account(
        user_id=current_user.id,
        account_id=account_id
    )


# --------------------------------------------------
# Retrieve account balance
# --------------------------------------------------

@router.get(
    "/{account_id}/balance",
    response_model=AccountBalanceResponse
)
def get_account_balance(
    account_id: UUID,
    current_user: AccountReader,
    db: DatabaseSession,
    response: Response
) -> AccountBalanceResponse:

    disable_auth_caching(response)

    return AccountService(db).get_balance(
        user_id=current_user.id,
        account_id=account_id
    )