from collections.abc import Callable
from typing import Annotated
from uuid import UUID

from fastapi import Depends, HTTPException, status

from fastapi.security import (
    HTTPBearer,
    HTTPAuthorizationCredentials
)

from sqlalchemy.orm import Session

from app.core.security import (
    DISABLED_PASSWORD_HASH,
    TokenValidationError,
    decode_access_token
)

from app.core.permissions import (
    Permission,
    has_all_permissions
)

from app.db.session import (
    get_db,
    get_auth_db
)

from app.models import User, UserRole

from app.repositories.user_repository import (
    UserRepository
)


# --------------------------------------------------
# Authentication scheme
# --------------------------------------------------

bearer_scheme = HTTPBearer(
    auto_error=False,
    scheme_name="AccessToken",
    description="Enter your JWT access token."
)


# --------------------------------------------------
# Database session dependencies
# --------------------------------------------------

DatabaseSession = Annotated[
    Session,
    Depends(get_db)
]

AuthDatabaseSession = Annotated[
    Session,
    Depends(get_auth_db)
]

BearerCredentials = Annotated[
    HTTPAuthorizationCredentials | None,
    Depends(bearer_scheme)
]


# --------------------------------------------------
# Authentication errors
# --------------------------------------------------

def authentication_error() -> HTTPException:

    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid or expired access token.",
        headers={
            "WWW-Authenticate": "Bearer",
            "Cache-Control": "no-store"
        }
    )


# --------------------------------------------------
# Authenticated user dependency
# --------------------------------------------------

def get_current_user(
    credentials: BearerCredentials,
    db: AuthDatabaseSession
) -> User:

    if (
        credentials is None
        or credentials.scheme.lower() != "bearer"
    ):

        raise authentication_error()

    try:

        claims = decode_access_token(
            credentials.credentials
        )

        user_id = UUID(claims.sub)

    except (TokenValidationError, ValueError):

        raise authentication_error() from None

    repository = UserRepository(db)

    user = repository.get_by_id(user_id)

    if (
        user is None
        or not user.is_active
        or user.password_hash == DISABLED_PASSWORD_HASH
    ):

        raise authentication_error()

    return user


CurrentUser = Annotated[
    User,
    Depends(get_current_user)
]


# --------------------------------------------------
# Authorization errors
# --------------------------------------------------

def authorization_error() -> HTTPException:

    return HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="Insufficient permissions.",
        headers={
            "Cache-Control": "no-store"
        }
    )


# --------------------------------------------------
# Role-based authorization
# --------------------------------------------------

def require_roles(
    *allowed_roles: UserRole
) -> Callable[..., User]:

    if not allowed_roles:

        raise ValueError(
            "At least one allowed role is required."
        )

    if not all(
        isinstance(role, UserRole)
        for role in allowed_roles
    ):

        raise ValueError("Invalid allowed role.")

    roles = frozenset(allowed_roles)

    def dependency(
        current_user: CurrentUser
    ) -> User:

        try:

            role = UserRole(current_user.role)

        except (ValueError, TypeError):

            raise authorization_error() from None

        if role not in roles:

            raise authorization_error()

        return current_user

    return dependency


# --------------------------------------------------
# Permission-based authorization
# --------------------------------------------------

def require_permissions(
    *permissions: Permission
) -> Callable[..., User]:

    if not permissions:

        raise ValueError(
            "At least one permission is required."
        )

    if not all(
        isinstance(permission, Permission)
        for permission in permissions
    ):

        raise ValueError("Invalid permission.")

    def dependency(
        current_user: CurrentUser
    ) -> User:

        if not has_all_permissions(
            current_user.role,
            *permissions
        ):

            raise authorization_error()

        return current_user

    return dependency


# --------------------------------------------------
# Role-specific user dependencies
# --------------------------------------------------

CustomerUser = Annotated[
    User,
    Depends(
        require_roles(UserRole.CUSTOMER)
    )
]

ReviewerUser = Annotated[
    User,
    Depends(
        require_roles(UserRole.REVIEWER)
    )
]

AdminUser = Annotated[
    User,
    Depends(
        require_roles(UserRole.ADMIN)
    )
]