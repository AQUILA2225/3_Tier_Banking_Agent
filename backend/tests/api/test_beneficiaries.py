from datetime import datetime, timezone
from unittest.mock import Mock
from uuid import UUID, uuid4

import pytest

from fastapi.testclient import TestClient

from app.main import app, fastapi_app
from app.db.session import get_db, get_auth_db
from app.core.security import create_access_token

from app.core.exceptions import (
    BadRequestException,
    ConflictException,
    NotFoundException
)

from app.models import User, UserRole
from app.repositories.user_repository import UserRepository

from app.schemas.beneficiary import (
    BeneficiaryCreateRequest,
    BeneficiaryUpdateRequest,
    BeneficiaryResponse,
    BeneficiaryListResponse
)

from app.api.v1.endpoints import beneficiaries


pytestmark = pytest.mark.api

BASE_URL = "/api/v1/beneficiaries"

CSRF_HEADERS = {
    "Origin": "http://localhost:5173",
    "X-CSRF-Protection": "1"
}

CREATE_PAYLOAD = {
    "account_number": "100000000002",
    "nickname": "Family Account"
}

UPDATE_PAYLOAD = {
    "nickname": "Updated Recipient"
}

OPERATIONS = [
    ("POST", "", CREATE_PAYLOAD),
    ("GET", "", None),
    ("GET", "/{id}", None),
    ("PATCH", "/{id}", UPDATE_PAYLOAD),
    ("DELETE", "/{id}", None)
]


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
def beneficiary_response():

    return BeneficiaryResponse(
        id=uuid4(),
        nickname="Family Account",
        masked_account_number="********0002",
        is_active=True,
        created_at=datetime.now(timezone.utc)
    )


@pytest.fixture
def auth_headers(customer):

    return {
        **CSRF_HEADERS,
        "Authorization": (
            f"Bearer {create_access_token(customer.id)}"
        )
    }


@pytest.fixture
def beneficiary_client(monkeypatch, customer):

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
            get_db, None
        )

        fastapi_app.dependency_overrides.pop(
            get_auth_db, None
        )


@pytest.fixture
def service_mock(monkeypatch, beneficiary_response):

    service = Mock()

    service.create_beneficiary.return_value = (
        beneficiary_response
    )

    service.list_beneficiaries.return_value = (
        BeneficiaryListResponse(
            beneficiaries=(beneficiary_response,)
        )
    )

    service.get_beneficiary.return_value = (
        beneficiary_response
    )

    service.update_beneficiary.return_value = (
        beneficiary_response.model_copy(
            update={"nickname": "Updated Recipient"}
        )
    )

    service.delete_beneficiary.return_value = None

    monkeypatch.setattr(
        beneficiaries,
        "BeneficiaryService",
        Mock(return_value=service)
    )

    return service


def assert_no_cache(response):

    assert response.headers["Cache-Control"] == "no-store"

    assert response.headers["Pragma"] == "no-cache"


def send_request(
    client,
    method,
    path,
    headers,
    payload=None
):

    kwargs = {"headers": headers}

    if payload is not None:
        kwargs["json"] = payload

    return client.request(
        method,
        path,
        **kwargs
    )


# --------------------------------------------------
# Successful operations
# --------------------------------------------------

def test_create_beneficiary(
    beneficiary_client,
    auth_headers,
    customer,
    service_mock
):

    response = beneficiary_client.post(
        BASE_URL,
        headers=auth_headers,
        json=CREATE_PAYLOAD
    )

    assert response.status_code == 201

    data = response.json()

    assert data["masked_account_number"] == "********0002"

    assert "account_number" not in data
    assert "account_id" not in data
    assert "user_id" not in data
    assert "balance" not in data

    service_mock.create_beneficiary.assert_called_once_with(
        user_id=customer.id,
        request=BeneficiaryCreateRequest(
            **CREATE_PAYLOAD
        ),
        request_id=UUID(
            response.headers["X-Request-ID"]
        )
    )

    assert_no_cache(response)


def test_list_beneficiaries(
    beneficiary_client,
    auth_headers,
    customer,
    service_mock
):

    response = beneficiary_client.get(
        BASE_URL,
        headers=auth_headers
    )

    assert response.status_code == 200

    assert len(response.json()["beneficiaries"]) == 1

    service_mock.list_beneficiaries.assert_called_once_with(
        user_id=customer.id
    )

    assert_no_cache(response)


def test_get_beneficiary(
    beneficiary_client,
    auth_headers,
    customer,
    beneficiary_response,
    service_mock
):

    beneficiary_id = beneficiary_response.id

    response = beneficiary_client.get(
        f"{BASE_URL}/{beneficiary_id}",
        headers=auth_headers
    )

    assert response.status_code == 200

    assert response.json()["id"] == str(beneficiary_id)

    service_mock.get_beneficiary.assert_called_once_with(
        user_id=customer.id,
        beneficiary_id=beneficiary_id
    )

    assert_no_cache(response)


def test_update_beneficiary(
    beneficiary_client,
    auth_headers,
    customer,
    beneficiary_response,
    service_mock
):

    beneficiary_id = beneficiary_response.id

    response = beneficiary_client.patch(
        f"{BASE_URL}/{beneficiary_id}",
        headers=auth_headers,
        json=UPDATE_PAYLOAD
    )

    assert response.status_code == 200

    assert response.json()["nickname"] == (
        "Updated Recipient"
    )

    service_mock.update_beneficiary.assert_called_once_with(
        user_id=customer.id,
        beneficiary_id=beneficiary_id,
        request=BeneficiaryUpdateRequest(
            **UPDATE_PAYLOAD
        ),
        request_id=UUID(
            response.headers["X-Request-ID"]
        )
    )

    assert_no_cache(response)


def test_delete_beneficiary(
    beneficiary_client,
    auth_headers,
    customer,
    beneficiary_response,
    service_mock
):

    beneficiary_id = beneficiary_response.id

    response = beneficiary_client.delete(
        f"{BASE_URL}/{beneficiary_id}",
        headers=auth_headers
    )

    assert response.status_code == 204

    assert response.content == b""

    service_mock.delete_beneficiary.assert_called_once_with(
        user_id=customer.id,
        beneficiary_id=beneficiary_id,
        request_id=UUID(
            response.headers["X-Request-ID"]
        )
    )

    assert_no_cache(response)


# --------------------------------------------------
# Authentication enforcement
# --------------------------------------------------

@pytest.mark.parametrize(
    "method, suffix, payload",
    OPERATIONS
)
def test_missing_access_token(
    beneficiary_client,
    beneficiary_response,
    service_mock,
    method,
    suffix,
    payload
):

    path = BASE_URL + suffix.format(
        id=beneficiary_response.id
    )

    response = send_request(
        beneficiary_client,
        method,
        path,
        CSRF_HEADERS,
        payload
    )

    assert response.status_code == 401

    assert response.headers["WWW-Authenticate"] == "Bearer"

    assert service_mock.mock_calls == []

    assert_no_cache(response)


# --------------------------------------------------
# Permission enforcement
# --------------------------------------------------

@pytest.mark.parametrize(
    "role",
    [UserRole.REVIEWER, UserRole.ADMIN]
)
@pytest.mark.parametrize(
    "method, suffix, payload",
    OPERATIONS
)
def test_insufficient_permissions(
    beneficiary_client,
    auth_headers,
    customer,
    beneficiary_response,
    service_mock,
    role,
    method,
    suffix,
    payload
):

    customer.role = role.value

    path = BASE_URL + suffix.format(
        id=beneficiary_response.id
    )

    response = send_request(
        beneficiary_client,
        method,
        path,
        auth_headers,
        payload
    )

    assert response.status_code == 403

    assert service_mock.mock_calls == []

    assert_no_cache(response)


# --------------------------------------------------
# CSRF protection
# --------------------------------------------------

@pytest.mark.parametrize(
    "method, suffix, payload",
    [
        ("POST", "", CREATE_PAYLOAD),
        ("PATCH", "/{id}", UPDATE_PAYLOAD),
        ("DELETE", "/{id}", None)
    ]
)
def test_mutation_requires_csrf_header(
    beneficiary_client,
    auth_headers,
    beneficiary_response,
    service_mock,
    method,
    suffix,
    payload
):

    headers = dict(auth_headers)

    headers.pop("X-CSRF-Protection")

    path = BASE_URL + suffix.format(
        id=beneficiary_response.id
    )

    response = send_request(
        beneficiary_client,
        method,
        path,
        headers,
        payload
    )

    assert response.status_code == 403

    assert service_mock.mock_calls == []

    assert_no_cache(response)


# --------------------------------------------------
# UUID validation
# --------------------------------------------------

@pytest.mark.parametrize(
    "method, payload",
    [
        ("GET", None),
        ("PATCH", UPDATE_PAYLOAD),
        ("DELETE", None)
    ]
)
def test_invalid_beneficiary_id(
    beneficiary_client,
    auth_headers,
    service_mock,
    method,
    payload
):

    response = send_request(
        beneficiary_client,
        method,
        f"{BASE_URL}/invalid-uuid",
        auth_headers,
        payload
    )

    assert response.status_code == 422

    assert service_mock.mock_calls == []

    assert_no_cache(response)


# --------------------------------------------------
# Request validation and sensitive input protection
# --------------------------------------------------

@pytest.mark.parametrize(
    "method, suffix, payload",
    [
        (
            "POST",
            "",
            {
                "account_number": "private-invalid-number",
                "nickname": "Family"
            }
        ),
        (
            "POST",
            "",
            {
                **CREATE_PAYLOAD,
                "user_id": str(uuid4())
            }
        ),
        (
            "PATCH",
            "/{id}",
            {"nickname": ""}
        ),
        (
            "PATCH",
            "/{id}",
            {
                **UPDATE_PAYLOAD,
                "is_active": False
            }
        )
    ]
)
def test_invalid_payload(
    beneficiary_client,
    auth_headers,
    beneficiary_response,
    service_mock,
    method,
    suffix,
    payload
):

    path = BASE_URL + suffix.format(
        id=beneficiary_response.id
    )

    response = send_request(
        beneficiary_client,
        method,
        path,
        auth_headers,
        payload
    )

    assert response.status_code == 422

    error = response.json()["error"]

    assert error["code"] == "VALIDATION_ERROR"

    assert error["details"] == []

    assert "private-invalid-number" not in response.text

    assert service_mock.mock_calls == []

    assert_no_cache(response)


# --------------------------------------------------
# Business exception handling
# --------------------------------------------------

@pytest.mark.parametrize(
    "method, suffix, payload, service_method, exception, expected",
    [
        (
            "POST", "", CREATE_PAYLOAD,
            "create_beneficiary",
            ConflictException("Beneficiary already exists."),
            409
        ),
        (
            "POST", "", CREATE_PAYLOAD,
            "create_beneficiary",
            BadRequestException("Recipient account is not active."),
            400
        ),
        (
            "POST", "", CREATE_PAYLOAD,
            "create_beneficiary",
            NotFoundException("Recipient account not found."),
            404
        ),
        (
            "GET", "/{id}", None,
            "get_beneficiary",
            NotFoundException("Beneficiary not found."),
            404
        )
    ]
)
def test_business_errors(
    beneficiary_client,
    auth_headers,
    beneficiary_response,
    service_mock,
    method,
    suffix,
    payload,
    service_method,
    exception,
    expected
):

    getattr(
        service_mock,
        service_method
    ).side_effect = exception

    path = BASE_URL + suffix.format(
        id=beneficiary_response.id
    )

    response = send_request(
        beneficiary_client,
        method,
        path,
        auth_headers,
        payload
    )

    assert response.status_code == expected

    assert response.json()["error"]["message"] == (
        exception.message
    )

    assert_no_cache(response)


# --------------------------------------------------
# Unexpected error protection
# --------------------------------------------------

def test_unexpected_error(
    beneficiary_client,
    auth_headers,
    service_mock
):

    service_mock.list_beneficiaries.side_effect = (
        RuntimeError("private-database-information")
    )

    response = beneficiary_client.get(
        BASE_URL,
        headers=auth_headers
    )

    assert response.status_code == 500

    assert "private-database-information" not in response.text

    assert response.json()["error"]["code"] == (
        "INTERNAL_SERVER_ERROR"
    )

    assert_no_cache(response)


# --------------------------------------------------
# Customer identity manipulation
# --------------------------------------------------

def test_query_parameter_cannot_override_owner(
    beneficiary_client,
    auth_headers,
    customer,
    service_mock
):
    response = beneficiary_client.get(
        BASE_URL,
        headers=auth_headers,
        params={"user_id": str(uuid4())}
    )
    assert response.status_code == 200

    service_mock.list_beneficiaries.assert_called_once_with(
        user_id=customer.id
    )