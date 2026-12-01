from typing import Annotated
from uuid import UUID

from fastapi import (
    APIRouter,
    Depends,
    Request,
    Response,
    status
)

from app.api.deps import (
    DatabaseSession,
    require_permissions
)

from app.core.permissions import Permission
from app.core.csrf import require_trusted_origin
from app.core.auth_cookies import disable_auth_caching

from app.models import User

from app.schemas.beneficiary import (
    BeneficiaryCreateRequest,
    BeneficiaryUpdateRequest,
    BeneficiaryResponse,
    BeneficiaryListResponse
)

from app.services.beneficiary_service import BeneficiaryService


router = APIRouter(
    prefix="/beneficiaries",
    tags=["Beneficiaries"]
)


BeneficiaryReader = Annotated[
    User,
    Depends(
        require_permissions(Permission.BENEFICIARY_READ)
    )
]

BeneficiaryManager = Annotated[
    User,
    Depends(
        require_permissions(Permission.BENEFICIARY_MANAGE)
    )
]


def get_request_id(request: Request) -> UUID | None:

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
# Create or reactivate beneficiary
# --------------------------------------------------

@router.post(
    "",
    response_model=BeneficiaryResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_trusted_origin)]
)
def create_beneficiary(
    payload: BeneficiaryCreateRequest,
    current_user: BeneficiaryManager,
    db: DatabaseSession,
    request: Request,
    response: Response
) -> BeneficiaryResponse:

    disable_auth_caching(response)

    return BeneficiaryService(db).create_beneficiary(
        user_id=current_user.id,
        request=payload,
        request_id=get_request_id(request)
    )


# --------------------------------------------------
# List active beneficiaries
# --------------------------------------------------

@router.get(
    "",
    response_model=BeneficiaryListResponse
)
def list_beneficiaries(
    current_user: BeneficiaryReader,
    db: DatabaseSession,
    response: Response
) -> BeneficiaryListResponse:

    disable_auth_caching(response)

    return BeneficiaryService(db).list_beneficiaries(
        user_id=current_user.id
    )


# --------------------------------------------------
# Retrieve beneficiary
# --------------------------------------------------

@router.get(
    "/{beneficiary_id}",
    response_model=BeneficiaryResponse
)
def get_beneficiary(
    beneficiary_id: UUID,
    current_user: BeneficiaryReader,
    db: DatabaseSession,
    response: Response
) -> BeneficiaryResponse:

    disable_auth_caching(response)

    return BeneficiaryService(db).get_beneficiary(
        user_id=current_user.id,
        beneficiary_id=beneficiary_id
    )


# --------------------------------------------------
# Update beneficiary nickname
# --------------------------------------------------

@router.patch(
    "/{beneficiary_id}",
    response_model=BeneficiaryResponse,
    dependencies=[Depends(require_trusted_origin)]
)
def update_beneficiary(
    beneficiary_id: UUID,
    payload: BeneficiaryUpdateRequest,
    current_user: BeneficiaryManager,
    db: DatabaseSession,
    request: Request,
    response: Response
) -> BeneficiaryResponse:

    disable_auth_caching(response)

    return BeneficiaryService(db).update_beneficiary(
        user_id=current_user.id,
        beneficiary_id=beneficiary_id,
        request=payload,
        request_id=get_request_id(request)
    )


# --------------------------------------------------
# Soft delete beneficiary
# --------------------------------------------------

@router.delete(
    "/{beneficiary_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    dependencies=[Depends(require_trusted_origin)]
)
def delete_beneficiary(
    beneficiary_id: UUID,
    current_user: BeneficiaryManager,
    db: DatabaseSession,
    request: Request
) -> Response:

    BeneficiaryService(db).delete_beneficiary(
        user_id=current_user.id,
        beneficiary_id=beneficiary_id,
        request_id=get_request_id(request)
    )

    response = Response(
        status_code=status.HTTP_204_NO_CONTENT
    )

    disable_auth_caching(response)

    return response