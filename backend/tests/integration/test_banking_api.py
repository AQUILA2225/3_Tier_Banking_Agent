from decimal import Decimal
from uuid import UUID, uuid4

import pytest

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.main import app, fastapi_app
from app.db.session import get_db, get_auth_db

from app.core.security import (
    create_access_token,
    hash_password
)

from app.models import (
    User,
    UserRole,
    Account,
    AccountType,
    AccountStatus,
    Beneficiary,
    AuditLog
)


pytestmark = pytest.mark.integration

ACCOUNTS_URL = "/api/v1/accounts"
BENEFICIARIES_URL = "/api/v1/beneficiaries"

CSRF_HEADERS = {
    "Origin": "http://localhost:5173",
    "X-CSRF-Protection": "1"
}


# --------------------------------------------------
# Real PostgreSQL test data
# --------------------------------------------------

@pytest.fixture
def banking_data(db_session):

    password_hash = hash_password(
        "TestBanking@2026!"
    )

    def create_user(role):

        user = User(
            full_name=f"Test {role.value}",
            email=f"{uuid4().hex}@example.com",
            password_hash=password_hash,
            role=role.value,
            is_active=True
        )

        db_session.add(user)
        db_session.flush()

        return user.id

    customer_a = create_user(UserRole.CUSTOMER)
    customer_b = create_user(UserRole.CUSTOMER)
    reviewer = create_user(UserRole.REVIEWER)
    admin = create_user(UserRole.ADMIN)

    prefix = str(
        uuid4().int % (10 ** 17)
    ).zfill(17)

    def create_account(
        owner_id,
        suffix,
        balance,
        status=AccountStatus.ACTIVE
    ):

        account = Account(
            user_id=owner_id,
            account_number=f"{prefix}{suffix}",
            account_type=AccountType.SAVINGS.value,
            balance=Decimal(balance),
            currency="INR",
            status=status.value
        )

        db_session.add(account)
        db_session.flush()

        return {
            "id": account.id,
            "number": account.account_number
        }

    data = {
        "customer_a": customer_a,
        "customer_b": customer_b,
        "reviewer": reviewer,
        "admin": admin,

        "account_a": create_account(
            customer_a, "001", "100000.00"
        ),

        "account_b": create_account(
            customer_b, "002", "50000.00"
        ),

        "frozen_account": create_account(
            customer_b,
            "003",
            "25000.00",
            AccountStatus.FROZEN
        ),

        "closed_account": create_account(
            customer_b,
            "004",
            "0.00",
            AccountStatus.CLOSED
        )
    }

    db_session.commit()

    return data


# --------------------------------------------------
# Real database dependency overrides
# --------------------------------------------------

@pytest.fixture
def banking_client(db_session, banking_data):

    connection = db_session.get_bind()

    def override_get_db():

        with Session(
            bind=connection,
            autoflush=False,
            expire_on_commit=False,
            join_transaction_mode="create_savepoint"
        ) as session:

            yield session

    def override_get_auth_db():

        with Session(
            bind=connection,
            autoflush=False,
            expire_on_commit=False,
            join_transaction_mode="rollback_only"
        ) as session:

            yield session

    previous_overrides = (
        fastapi_app.dependency_overrides.copy()
    )

    fastapi_app.dependency_overrides[get_db] = (
        override_get_db
    )

    fastapi_app.dependency_overrides[get_auth_db] = (
        override_get_auth_db
    )

    try:

        with TestClient(
            app,
            raise_server_exceptions=False
        ) as client:

            yield client

    finally:

        fastapi_app.dependency_overrides.clear()

        fastapi_app.dependency_overrides.update(
            previous_overrides
        )


# --------------------------------------------------
# Helpers
# --------------------------------------------------

def auth_headers(user_id):

    return {
        **CSRF_HEADERS,
        "Authorization": (
            f"Bearer {create_access_token(user_id)}"
        )
    }


def assert_no_cache(response):

    assert response.headers["Cache-Control"] == "no-store"
    assert response.headers["Pragma"] == "no-cache"


@pytest.fixture
def beneficiary(banking_client, banking_data):

    response = banking_client.post(
        BENEFICIARIES_URL,
        headers=auth_headers(
            banking_data["customer_a"]
        ),
        json={
            "account_number": (
                banking_data["account_b"]["number"]
            ),
            "nickname": "Family Account"
        }
    )

    assert response.status_code == 201, response.text

    return response.json()


# --------------------------------------------------
# Account integration tests
# --------------------------------------------------

def test_list_owned_accounts(
    banking_client,
    banking_data
):

    response = banking_client.get(
        ACCOUNTS_URL,
        headers=auth_headers(
            banking_data["customer_a"]
        )
    )

    assert response.status_code == 200

    accounts = response.json()["accounts"]

    assert len(accounts) == 1

    assert accounts[0]["id"] == str(
        banking_data["account_a"]["id"]
    )

    assert accounts[0]["balance"] == "100000.00"

    assert_no_cache(response)


def test_get_owned_account(
    banking_client,
    banking_data
):

    account_id = banking_data["account_a"]["id"]

    response = banking_client.get(
        f"{ACCOUNTS_URL}/{account_id}",
        headers=auth_headers(
            banking_data["customer_a"]
        )
    )

    assert response.status_code == 200

    data = response.json()

    assert data["id"] == str(account_id)
    assert data["currency"] == "INR"
    assert data["balance"] == "100000.00"
    assert "user_id" not in data

    assert_no_cache(response)


def test_get_account_balance(
    banking_client,
    banking_data
):

    account_id = banking_data["account_a"]["id"]

    response = banking_client.get(
        f"{ACCOUNTS_URL}/{account_id}/balance",
        headers=auth_headers(
            banking_data["customer_a"]
        )
    )

    assert response.status_code == 200

    assert response.json()["balance"] == "100000.00"

    assert_no_cache(response)


@pytest.mark.parametrize(
    "suffix",
    ["", "/balance"]
)
def test_foreign_account_access(
    banking_client,
    banking_data,
    suffix
):

    foreign_id = banking_data["account_b"]["id"]

    response = banking_client.get(
        f"{ACCOUNTS_URL}/{foreign_id}{suffix}",
        headers=auth_headers(
            banking_data["customer_a"]
        )
    )

    assert response.status_code == 404

    assert response.json()["error"]["message"] == (
        "Account not found."
    )

    assert_no_cache(response)


@pytest.mark.parametrize(
    "suffix",
    ["", "/balance"]
)
def test_missing_account(
    banking_client,
    banking_data,
    suffix
):

    response = banking_client.get(
        f"{ACCOUNTS_URL}/{uuid4()}{suffix}",
        headers=auth_headers(
            banking_data["customer_a"]
        )
    )

    assert response.status_code == 404

    assert response.json()["error"]["message"] == (
        "Account not found."
    )


# --------------------------------------------------
# Beneficiary integration tests
# --------------------------------------------------

def test_create_beneficiary(
    beneficiary,
    banking_data
):

    expected_mask = (
        "*" * 16
        + banking_data["account_b"]["number"][-4:]
    )

    assert beneficiary["masked_account_number"] == (
        expected_mask
    )

    assert beneficiary["nickname"] == "Family Account"
    assert beneficiary["is_active"] is True

    assert set(beneficiary) == {
        "id",
        "nickname",
        "masked_account_number",
        "is_active",
        "created_at"
    }


def test_list_owned_beneficiaries(
    banking_client,
    banking_data,
    beneficiary
):

    response = banking_client.get(
        BENEFICIARIES_URL,
        headers=auth_headers(
            banking_data["customer_a"]
        )
    )

    assert response.status_code == 200

    assert response.json()["beneficiaries"] == [
        beneficiary
    ]


def test_get_owned_beneficiary(
    banking_client,
    banking_data,
    beneficiary
):

    beneficiary_id = beneficiary["id"]

    response = banking_client.get(
        f"{BENEFICIARIES_URL}/{beneficiary_id}",
        headers=auth_headers(
            banking_data["customer_a"]
        )
    )

    assert response.status_code == 200
    assert response.json() == beneficiary


def test_update_beneficiary(
    banking_client,
    banking_data,
    beneficiary
):

    beneficiary_id = beneficiary["id"]

    response = banking_client.patch(
        f"{BENEFICIARIES_URL}/{beneficiary_id}",
        headers=auth_headers(
            banking_data["customer_a"]
        ),
        json={
            "nickname": "Updated Recipient"
        }
    )

    assert response.status_code == 200

    assert response.json()["nickname"] == (
        "Updated Recipient"
    )

    assert response.json()["id"] == beneficiary_id

    assert_no_cache(response)


def test_duplicate_beneficiary(
    banking_client,
    banking_data,
    beneficiary
):

    response = banking_client.post(
        BENEFICIARIES_URL,
        headers=auth_headers(
            banking_data["customer_a"]
        ),
        json={
            "account_number": (
                banking_data["account_b"]["number"]
            ),
            "nickname": "Duplicate Recipient"
        }
    )

    assert response.status_code == 409

    assert response.json()["error"]["message"] == (
        "Beneficiary already exists."
    )


@pytest.mark.parametrize(
    "account_key",
    [
        "account_a",
        "frozen_account",
        "closed_account"
    ]
)
def test_invalid_recipient(
    banking_client,
    banking_data,
    account_key
):

    response = banking_client.post(
        BENEFICIARIES_URL,
        headers=auth_headers(
            banking_data["customer_a"]
        ),
        json={
            "account_number": (
                banking_data[account_key]["number"]
            ),
            "nickname": "Invalid Recipient"
        }
    )

    assert response.status_code == 400


def test_missing_recipient(
    banking_client,
    banking_data
):

    response = banking_client.post(
        BENEFICIARIES_URL,
        headers=auth_headers(
            banking_data["customer_a"]
        ),
        json={
            "account_number": "0" * 20,
            "nickname": "Missing Recipient"
        }
    )

    assert response.status_code == 404


def test_foreign_beneficiary_not_listed(
    banking_client,
    banking_data,
    beneficiary
):

    response = banking_client.get(
        BENEFICIARIES_URL,
        headers=auth_headers(
            banking_data["customer_b"]
        )
    )

    assert response.status_code == 200

    assert response.json() == {
        "beneficiaries": []
    }


@pytest.mark.parametrize(
    "method",
    ["GET", "PATCH", "DELETE"]
)
def test_foreign_beneficiary_access(
    banking_client,
    banking_data,
    beneficiary,
    method
):

    beneficiary_id = beneficiary["id"]

    kwargs = {
        "headers": auth_headers(
            banking_data["customer_b"]
        )
    }

    if method == "PATCH":

        kwargs["json"] = {
            "nickname": "Unauthorized Update"
        }

    response = banking_client.request(
        method,
        f"{BENEFICIARIES_URL}/{beneficiary_id}",
        **kwargs
    )

    assert response.status_code == 404

    assert response.json()["error"]["message"] == (
        "Beneficiary not found."
    )

    # Confirm unauthorized operations did not
    # modify the original beneficiary.

    owner_response = banking_client.get(
        f"{BENEFICIARIES_URL}/{beneficiary_id}",
        headers=auth_headers(
            banking_data["customer_a"]
        )
    )

    assert owner_response.status_code == 200
    assert owner_response.json() == beneficiary


# --------------------------------------------------
# Full beneficiary lifecycle
# --------------------------------------------------

def test_beneficiary_lifecycle(
    banking_client,
    banking_data,
    beneficiary,
    db_session
):

    beneficiary_id = beneficiary["id"]

    headers = auth_headers(
        banking_data["customer_a"]
    )

    detail_url = (
        f"{BENEFICIARIES_URL}/{beneficiary_id}"
    )

    # Update

    updated = banking_client.patch(
        detail_url,
        headers=headers,
        json={"nickname": "Updated Recipient"}
    )

    assert updated.status_code == 200

    # Soft delete

    deleted = banking_client.delete(
        detail_url,
        headers=headers
    )

    assert deleted.status_code == 204
    assert deleted.content == b""

    # Hidden after deletion

    hidden = banking_client.get(
        detail_url,
        headers=headers
    )

    assert hidden.status_code == 404

    listing = banking_client.get(
        BENEFICIARIES_URL,
        headers=headers
    )

    assert listing.json() == {
        "beneficiaries": []
    }

    # Reactivate

    restored = banking_client.post(
        BENEFICIARIES_URL,
        headers=headers,
        json={
            "account_number": (
                banking_data["account_b"]["number"]
            ),
            "nickname": "Restored Recipient"
        }
    )

    assert restored.status_code == 201

    data = restored.json()

    assert data["id"] == beneficiary_id
    assert data["is_active"] is True
    assert data["nickname"] == "Restored Recipient"

    assert data["created_at"] == (
        beneficiary["created_at"]
    )

    # Verify actual PostgreSQL persistence

    with db_session.begin():

        records = db_session.scalars(
            select(Beneficiary).where(
                Beneficiary.user_id
                == banking_data["customer_a"],

                Beneficiary.account_id
                == banking_data["account_b"]["id"]
            )
        ).all()

        assert len(records) == 1
        assert records[0].is_active is True

        assert records[0].nickname == (
            "Restored Recipient"
        )


# --------------------------------------------------
# Authentication and authorization
# --------------------------------------------------

@pytest.mark.parametrize(
    "url",
    [ACCOUNTS_URL, BENEFICIARIES_URL]
)
def test_missing_token(
    banking_client,
    url
):

    response = banking_client.get(url)

    assert response.status_code == 401

    assert response.headers["WWW-Authenticate"] == (
        "Bearer"
    )


@pytest.mark.parametrize(
    "url",
    [ACCOUNTS_URL, BENEFICIARIES_URL]
)
def test_invalid_token(
    banking_client,
    url
):

    response = banking_client.get(
        url,
        headers={
            "Authorization": "Bearer invalid-token"
        }
    )

    assert response.status_code == 401


@pytest.mark.parametrize(
    "role",
    ["reviewer", "admin"]
)
@pytest.mark.parametrize(
    "url",
    [ACCOUNTS_URL, BENEFICIARIES_URL]
)
def test_role_permissions(
    banking_client,
    banking_data,
    role,
    url
):

    response = banking_client.get(
        url,
        headers=auth_headers(
            banking_data[role]
        )
    )

    assert response.status_code == 403


def test_disabled_customer(
    banking_client,
    banking_data,
    db_session
):

    user_id = banking_data["customer_a"]

    headers = auth_headers(user_id)

    with db_session.begin():

        user = db_session.get(User, user_id)
        user.is_active = False

    response = banking_client.get(
        ACCOUNTS_URL,
        headers=headers
    )

    assert response.status_code == 401


# --------------------------------------------------
# CSRF protection
# --------------------------------------------------

def test_mutation_without_csrf(
    banking_client,
    banking_data
):

    headers = auth_headers(
        banking_data["customer_a"]
    )

    headers.pop("X-CSRF-Protection")

    response = banking_client.post(
        BENEFICIARIES_URL,
        headers=headers,
        json={
            "account_number": (
                banking_data["account_b"]["number"]
            ),
            "nickname": "Rejected Recipient"
        }
    )

    assert response.status_code == 403


# --------------------------------------------------
# Transactional audit persistence
# --------------------------------------------------

def test_audit_request_correlation(
    banking_client,
    banking_data,
    db_session
):

    response = banking_client.post(
        BENEFICIARIES_URL,
        headers=auth_headers(
            banking_data["customer_a"]
        ),
        json={
            "account_number": (
                banking_data["account_b"]["number"]
            ),
            "nickname": "Audited Recipient"
        }
    )

    assert response.status_code == 201

    request_id = UUID(
        response.headers["X-Request-ID"]
    )

    beneficiary_id = UUID(
        response.json()["id"]
    )

    with db_session.begin():

        audit = db_session.scalar(
            select(AuditLog).where(
                AuditLog.entity_id == beneficiary_id,
                AuditLog.action == "BENEFICIARY_CREATED"
            )
        )

        assert audit is not None

        assert audit.request_id == request_id

        assert audit.user_id == (
            banking_data["customer_a"]
        )

        assert audit.entity_type == "BENEFICIARY"

        assert audit.event_details == {
            "category": "BENEFICIARY_MANAGEMENT"
        }


# --------------------------------------------------
# Account balance preservation
# --------------------------------------------------

def test_beneficiary_mutations_preserve_balances(
    banking_client,
    banking_data,
    beneficiary,
    db_session
):

    headers = auth_headers(
        banking_data["customer_a"]
    )

    beneficiary_id = beneficiary["id"]

    detail_url = (
        f"{BENEFICIARIES_URL}/{beneficiary_id}"
    )

    updated = banking_client.patch(
        detail_url,
        headers=headers,
        json={"nickname": "Updated Recipient"}
    )

    assert updated.status_code == 200

    deleted = banking_client.delete(
        detail_url,
        headers=headers
    )

    assert deleted.status_code == 204

    with db_session.begin():

        source = db_session.get(
            Account,
            banking_data["account_a"]["id"]
        )

        recipient = db_session.get(
            Account,
            banking_data["account_b"]["id"]
        )

        assert source.balance == Decimal("100000.00")

        assert recipient.balance == Decimal("50000.00")