from typing import Annotated
from uuid import UUID

from fastapi import (
    APIRouter,
    Depends,
    Query,
    Request,
    Response,
    status
)

from app.api.deps import (
    DatabaseSession,
    require_permissions
)

from app.core.auth_cookies import disable_auth_caching

from app.core.csrf import require_trusted_origin

from app.core.permissions import Permission

from app.models import User

from app.schemas.transaction import (
    TransferRequest,
    TransactionResponse,
    TransactionListResponse
)

from app.services.transfer_service import TransferService

from app.services.transaction_history_service import (
    TransactionHistoryService
)


router = APIRouter(
    prefix="/transactions",
    tags=["Transactions"]
)


# --------------------------------------------------
# Permission dependencies
# --------------------------------------------------

TransactionReader = Annotated[
    User,
    Depends(
        require_permissions(
            Permission.TRANSACTION_READ
        )
    )
]

TransferInitiator = Annotated[
    User,
    Depends(
        require_permissions(
            Permission.TRANSFER_INITIATE
        )
    )
]


# --------------------------------------------------
# Request ID extraction
# --------------------------------------------------

def get_request_id(
    request: Request
) -> UUID | None:

    request_id = getattr(
        request.state,
        "request_id",
        None
    )

    if request_id is None:

        return None

    try:

        return UUID(str(request_id))

    except (ValueError, TypeError):

        return None


# --------------------------------------------------
# Initiate transfer
# --------------------------------------------------

@router.post(
    "/transfer",
    response_model=TransactionResponse,
    status_code=status.HTTP_201_CREATED,
    responses={
        200: {
            "model": TransactionResponse,
            "description": "Existing idempotent transfer"
        }
    },
    dependencies=[
        Depends(require_trusted_origin)
    ]
)
def initiate_transfer(
    payload: TransferRequest,
    current_user: TransferInitiator,
    db: DatabaseSession,
    request: Request,
    response: Response
) -> TransactionResponse:

    service = TransferService(db)

    result = service.initiate_transfer(
        user_id=current_user.id,
        request=payload,
        request_id=get_request_id(request)
    )

    if not result.created:

        response.status_code = status.HTTP_200_OK

    disable_auth_caching(response)

    return result.transaction


# --------------------------------------------------
# Transaction history
# --------------------------------------------------

@router.get(
    "",
    response_model=TransactionListResponse
)
def list_transactions(
    current_user: TransactionReader,
    db: DatabaseSession,
    response: Response,
    limit: Annotated[
        int,
        Query(ge=1, le=100)
    ] = 20,
    offset: Annotated[
        int,
        Query(ge=0, le=2147483647)
    ] = 0
) -> TransactionListResponse:

    service = TransactionHistoryService(db)

    result = service.list_transactions(
        user_id=current_user.id,
        limit=limit,
        offset=offset
    )

    disable_auth_caching(response)

    return result


# --------------------------------------------------
# Transaction details and status
# --------------------------------------------------

@router.get(
    "/{transaction_id}",
    response_model=TransactionResponse
)
def get_transaction(
    transaction_id: UUID,
    current_user: TransactionReader,
    db: DatabaseSession,
    response: Response
) -> TransactionResponse:

    service = TransactionHistoryService(db)

    result = service.get_transaction(
        user_id=current_user.id,
        transaction_id=transaction_id
    )

    disable_auth_caching(response)

    return result