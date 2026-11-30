from datetime import datetime, timezone
from decimal import Decimal
from unittest.mock import Mock
from uuid import uuid4

import pytest

from fastapi.testclient import TestClient

from app.main import app, fastapi_app

from app.db.session import get_db, get_auth_db

from app.core.security import create_access_token

from app.core.exceptions import NotFoundException

from app.models import User, UserRole

from app.repositories.user_repository import (
    UserRepository
)

from app.schemas.account import (
    AccountResponse,
    AccountBalanceResponse,
    AccountListResponse
)

from app.api.v1.endpoints import accounts


pytestmark = pytest.mark.api

BASE_URL = "/api/v1/accounts"


# --------------------------------------------------
# Fixtures
# --------------------------------------------------

@pytest.fixture
def customer():

    return User(
        id=uuid4(),
        full_name="Test Customer",
        email="customer@example.com",
        password_hash="test-only-password-hash",
        role=UserRole.CUSTOMER.value,
        is_active=True
    )


@pytest.fixture
def account_response():

    now = datetime.now(timezone.utc)

    return AccountResponse(
        id=uuid4(),
        account_number="100000000001",
        account_type="SAVINGS",
        balance=Decimal("100000.00"),
        currency="INR",
        status="ACTIVE",
        created_at=now,
        updated_at=now
    )


@pytest.fixture
def auth_headers(customer):

    token = create_access_token(customer.id)

    return {
        "Authorization": f"Bearer {token}"
    }


@pytest.fixture
def account_client(monkeypatch, customer):

    fastapi_app.dependency_overrides[get_db] = (
        lambda: Mock()
    )

    fastapi_app.dependency_overrides[get_auth_db] = (
        lambda: Mock()
    )

    monkeypatch.setattr(
        UserRepository,
        "get_by_id",
        Mock(return_value=customer)
    )

    try:

        with TestClient(
            app,
            raise_server_exceptions=False
        ) as client:

            yield client

    finally:

        fastapi_app.dependency_overrides.pop(
            get_db,
            None
        )

        fastapi_app.dependency_overrides.pop(
            get_auth_db,
            None
        )


@pytest.fixture
def service_mock(monkeypatch, account_response):

    service = Mock()

    service.list_accounts.return_value = (
        AccountListResponse(
            accounts=(account_response,)
        )
    )

    service.get_account.return_value = (
        account_response
    )

    service.get_balance.return_value = (
        AccountBalanceResponse.model_validate(
            account_response.model_dump()
        )
    )

    monkeypatch.setattr(
        accounts,
        "AccountService",
        Mock(return_value=service)
    )

    return service


def assert_no_cache(response):

    assert response.headers["Cache-Control"] == (
        "no-store"
    )

    assert response.headers["Pragma"] == "no-cache"


# --------------------------------------------------
# Successful account requests
# --------------------------------------------------

def test_list_accounts(
    account_client,
    auth_headers,
    customer,
    account_response,
    service_mock
):

    response = account_client.get(
        BASE_URL,
        headers=auth_headers
    )

    assert response.status_code == 200

    data = response.json()

    assert len(data["accounts"]) == 1

    assert data["accounts"][0]["id"] == str(
        account_response.id
    )

    service_mock.list_accounts.assert_called_once_with(
        user_id=customer.id
    )

    assert_no_cache(response)


def test_get_account(
    account_client,
    auth_headers,
    customer,
    account_response,
    service_mock
):

    response = account_client.get(
        f"{BASE_URL}/{account_response.id}",
        headers=auth_headers
    )

    assert response.status_code == 200

    data = response.json()

    assert data["balance"] == "100000.00"

    assert data["account_number"] == "100000000001"

    assert "user_id" not in data

    assert "password_hash" not in data

    service_mock.get_account.assert_called_once_with(
        user_id=customer.id,
        account_id=account_response.id
    )

    assert_no_cache(response)


def test_get_account_balance(
    account_client,
    auth_headers,
    customer,
    account_response,
    service_mock
):

    response = account_client.get(
        f"{BASE_URL}/{account_response.id}/balance",
        headers=auth_headers
    )

    assert response.status_code == 200

    data = response.json()

    assert data["balance"] == "100000.00"

    assert data["currency"] == "INR"

    assert "created_at" not in data

    assert "updated_at" not in data

    service_mock.get_balance.assert_called_once_with(
        user_id=customer.id,
        account_id=account_response.id
    )

    assert_no_cache(response)


def test_empty_account_list(
    account_client,
    auth_headers,
    service_mock
):

    service_mock.list_accounts.return_value = (
        AccountListResponse(accounts=())
    )

    response = account_client.get(
        BASE_URL,
        headers=auth_headers
    )

    assert response.status_code == 200

    assert response.json() == {
        "accounts": []
    }


# --------------------------------------------------
# Authentication enforcement
# --------------------------------------------------

@pytest.mark.parametrize(
    "suffix",
    ["", "/{id}", "/{id}/balance"]
)
def test_missing_access_token(
    account_client,
    account_response,
    service_mock,
    suffix
):

    path = BASE_URL + suffix.format(
        id=account_response.id
    )

    response = account_client.get(path)

    assert response.status_code == 401

    assert response.headers["WWW-Authenticate"] == (
        "Bearer"
    )

    assert service_mock.mock_calls == []

    assert_no_cache(response)


# --------------------------------------------------
# Role-based access control
# --------------------------------------------------

@pytest.mark.parametrize(
    "role",
    [UserRole.REVIEWER, UserRole.ADMIN]
)
@pytest.mark.parametrize(
    "suffix",
    ["", "/{id}", "/{id}/balance"]
)
def test_insufficient_permissions(
    account_client,
    auth_headers,
    customer,
    account_response,
    service_mock,
    role,
    suffix
):

    customer.role = role.value

    path = BASE_URL + suffix.format(
        id=account_response.id
    )

    response = account_client.get(
        path,
        headers=auth_headers
    )

    assert response.status_code == 403

    assert service_mock.mock_calls == []

    assert_no_cache(response)


# --------------------------------------------------
# UUID validation
# --------------------------------------------------

@pytest.mark.parametrize(
    "suffix",
    ["/invalid-uuid", "/invalid-uuid/balance"]
)
def test_invalid_account_id(
    account_client,
    auth_headers,
    service_mock,
    suffix
):

    response = account_client.get(
        BASE_URL + suffix,
        headers=auth_headers
    )

    assert response.status_code == 422

    assert service_mock.mock_calls == []

    assert_no_cache(response)


# --------------------------------------------------
# Missing and foreign account error handling
# --------------------------------------------------

@pytest.mark.parametrize(
    "method_name, suffix",
    [
        ("get_account", ""),
        ("get_balance", "/balance")
    ]
)
@pytest.mark.parametrize(
    "account_kind",
    ["missing", "foreign"]
)
def test_account_not_found(
    account_client,
    auth_headers,
    customer,
    account_response,
    service_mock,
    method_name,
    suffix,
    account_kind
):

    account_id = (
        uuid4()
        if account_kind == "missing"
        else account_response.id
    )

    method = getattr(
        service_mock,
        method_name
    )

    method.side_effect = NotFoundException(
        "Account not found."
    )

    response = account_client.get(
        f"{BASE_URL}/{account_id}{suffix}",
        headers=auth_headers
    )

    assert response.status_code == 404

    assert response.json()["error"]["code"] == (
        "NOT_FOUND"
    )

    assert response.json()["error"]["message"] == (
        "Account not found."
    )

    method.assert_called_once_with(
        user_id=customer.id,
        account_id=account_id
    )

    assert_no_cache(response)


# --------------------------------------------------
# Unexpected error protection
# --------------------------------------------------

def test_unexpected_server_error(
    account_client,
    auth_headers,
    service_mock
):

    service_mock.list_accounts.side_effect = (
        RuntimeError("private-database-information")
    )

    response = account_client.get(
        BASE_URL,
        headers=auth_headers
    )

    assert response.status_code == 500

    assert "private-database-information" not in (
        response.text
    )

    assert response.json()["error"]["code"] == (
        "INTERNAL_SERVER_ERROR"
    )

    assert response.json()["error"]["request_id"] == (
        response.headers["X-Request-ID"]
    )

    assert_no_cache(response)


# --------------------------------------------------
# Customer identity manipulation protection
# --------------------------------------------------

def test_query_parameter_cannot_override_owner(
    account_client,
    auth_headers,
    customer,
    service_mock
):

    foreign_user_id = uuid4()

    response = account_client.get(
        BASE_URL,
        params={
            "user_id": str(foreign_user_id)
        },
        headers=auth_headers
    )

    assert response.status_code == 200

    service_mock.list_accounts.assert_called_once_with(
        user_id=customer.id
    )