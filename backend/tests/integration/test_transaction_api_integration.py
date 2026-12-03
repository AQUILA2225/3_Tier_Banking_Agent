from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import uuid4

import jwt
import pytest

from fastapi.testclient import TestClient

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import settings

from app.core.security import create_access_token

from app.db.session import get_db, get_auth_db

from app.main import app, fastapi_app

from app.models import (
    User,
    UserRole,
    Account,
    AccountType,
    AccountStatus,
    Beneficiary,
    Transaction,
    TransactionStatus,
    AuditLog
)

from app.repositories.transaction_repository import (
    TransactionRepository
)


pytestmark = pytest.mark.integration

BASE_URL = "/api/v1/transactions"

TRANSFER_URL = f"{BASE_URL}/transfer"

TRUSTED_HEADERS = {
    "Origin": "http://localhost:5173",
    "X-CSRF-Protection": "1"
}


# --------------------------------------------------
# Real database test fixtures
# --------------------------------------------------

@pytest.fixture
def banking_data(db_session):

    def create_user(role):

        user = User(
            full_name="Integration Test User",
            email=f"{uuid4().hex}@example.com",
            password_hash="test-only-password-hash",
            role=role.value,
            is_active=True
        )

        db_session.add(user)
        db_session.flush()

        return user

    customer = create_user(UserRole.CUSTOMER)
    recipient = create_user(UserRole.CUSTOMER)
    reviewer = create_user(UserRole.REVIEWER)
    admin = create_user(UserRole.ADMIN)

    prefix = str(
        uuid4().int % (10 ** 17)
    ).zfill(17)

    def create_account(user, suffix, balance):

        account = Account(
            user_id=user.id,
            account_number=f"{prefix}{suffix}",
            account_type=AccountType.SAVINGS.value,
            balance=Decimal(balance),
            currency="INR",
            status=AccountStatus.ACTIVE.value
        )

        db_session.add(account)
        db_session.flush()

        return account

    source = create_account(
        customer, "001", "100000.00"
    )

    destination = create_account(
        recipient, "002", "50000.00"
    )

    def create_beneficiary(user, account):

        beneficiary = Beneficiary(
            user_id=user.id,
            account_id=account.id,
            nickname="Integration recipient",
            is_active=True
        )

        db_session.add(beneficiary)
        db_session.flush()

        return beneficiary

    beneficiary = create_beneficiary(
        customer,
        destination
    )

    reverse_beneficiary = create_beneficiary(
        recipient,
        source
    )

    data = {
        "customer_id": customer.id,
        "recipient_id": recipient.id,
        "reviewer_id": reviewer.id,
        "admin_id": admin.id,
        "source_id": source.id,
        "destination_id": destination.id,
        "beneficiary_id": beneficiary.id,
        "reverse_beneficiary_id": (
            reverse_beneficiary.id
        )
    }

    db_session.commit()

    return data


# --------------------------------------------------
# Real application with isolated database sessions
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
        ) as db:

            try:

                yield db

            except Exception:

                db.rollback()
                raise

    def override_get_auth_db():

        with Session(
            bind=connection,
            autoflush=False,
            expire_on_commit=False,
            join_transaction_mode="rollback_only"
        ) as db:

            yield db

    previous_overrides = (
        fastapi_app.dependency_overrides.copy()
    )

    fastapi_app.dependency_overrides[
        get_db
    ] = override_get_db

    fastapi_app.dependency_overrides[
        get_auth_db
    ] = override_get_auth_db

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
# JWT authentication
# --------------------------------------------------

def auth_headers(user_id):

    token = create_access_token(user_id)

    return {
        **TRUSTED_HEADERS,
        "Authorization": f"Bearer {token}"
    }


@pytest.fixture
def customer_headers(banking_data):

    return auth_headers(
        banking_data["customer_id"]
    )


# --------------------------------------------------
# Transfer payload factory
# --------------------------------------------------

@pytest.fixture
def payload(banking_data):

    return {
        "source_account_id": str(
            banking_data["source_id"]
        ),
        "beneficiary_id": str(
            banking_data["beneficiary_id"]
        ),
        "amount": "5000.00",
        "idempotency_key": str(uuid4()),
        "description": "Integration transfer"
    }


@pytest.fixture
def create_transfer(
    banking_client,
    customer_headers,
    payload
):

    def factory(**changes):

        request_body = {
            **payload,
            "idempotency_key": str(uuid4()),
            **changes
        }

        response = banking_client.post(
            TRANSFER_URL,
            json=request_body,
            headers=customer_headers
        )

        assert response.status_code == 201, (
            response.text
        )

        return response.json()

    return factory


# --------------------------------------------------
# Database verification helpers
# --------------------------------------------------

def count_transactions(db_session, user_id):

    with db_session.begin():

        return TransactionRepository(
            db_session
        ).count_by_user_id(user_id)


def count_audits(
    db_session,
    transaction_id,
    action
):

    with db_session.begin():

        statement = select(
            func.count(AuditLog.id)
        ).where(
            AuditLog.transaction_id == transaction_id,
            AuditLog.action == action
        )

        return db_session.scalar(statement)


def read_balances(db_session, banking_data):

    with db_session.begin():

        source = db_session.get(
            Account,
            banking_data["source_id"],
            populate_existing=True
        )

        destination = db_session.get(
            Account,
            banking_data["destination_id"],
            populate_existing=True
        )

        return source.balance, destination.balance


# --------------------------------------------------
# Transfer initiation
# --------------------------------------------------

def test_real_transfer_initiation(
    banking_client,
    banking_data,
    db_session,
    customer_headers,
    payload
):

    response = banking_client.post(
        TRANSFER_URL,
        json=payload,
        headers=customer_headers
    )

    assert response.status_code == 201

    data = response.json()

    assert data["status"] == "PENDING"
    assert data["amount"] == "5000.00"
    assert data["currency"] == "INR"

    assert "no-store" in (
        response.headers["Cache-Control"]
    )

    with db_session.begin():

        transaction = db_session.scalar(
            select(Transaction).where(
                Transaction.initiated_by
                == banking_data["customer_id"]
            )
        )

        assert transaction is not None

        assert str(transaction.id) == data["id"]

        assert transaction.source_account_id == (
            banking_data["source_id"]
        )

        assert transaction.destination_account_id == (
            banking_data["destination_id"]
        )

        assert transaction.amount == Decimal("5000.00")

        assert transaction.status == (
            TransactionStatus.PENDING.value
        )


def test_public_initiation_preserves_balances(
    db_session,
    banking_data,
    create_transfer
):

    create_transfer()

    assert read_balances(
        db_session,
        banking_data
    ) == (
        Decimal("100000.00"),
        Decimal("50000.00")
    )


def test_persisted_audit_request_id(
    banking_client,
    db_session,
    banking_data,
    customer_headers,
    payload
):

    from uuid import UUID

    response = banking_client.post(
        TRANSFER_URL,
        json=payload,
        headers=customer_headers
    )

    assert response.status_code == 201

    transaction_id = UUID(
        response.json()["id"]
    )

    with db_session.begin():

        audit = db_session.scalars(
            select(AuditLog).where(
                AuditLog.transaction_id
                == transaction_id,

                AuditLog.action
                == "TRANSFER_INITIATED"
            )
        ).one()

        assert audit.user_id == (
            banking_data["customer_id"]
        )

        assert str(audit.request_id) == (
            response.headers["X-Request-ID"]
        )

        assert audit.entity_id == transaction_id

        assert audit.event_details["amount"] == (
            "5000.00"
        )


# --------------------------------------------------
# Real idempotency
# --------------------------------------------------

def test_real_idempotent_replay(
    banking_client,
    db_session,
    banking_data,
    customer_headers,
    payload
):

    from uuid import UUID

    first = banking_client.post(
        TRANSFER_URL,
        json=payload,
        headers=customer_headers
    )

    second = banking_client.post(
        TRANSFER_URL,
        json=payload,
        headers=customer_headers
    )

    assert first.status_code == 201
    assert second.status_code == 200

    assert first.json()["id"] == second.json()["id"]

    assert count_transactions(
        db_session,
        banking_data["customer_id"]
    ) == 1

    assert count_audits(
        db_session,
        UUID(first.json()["id"]),
        "TRANSFER_INITIATED"
    ) == 1


def test_real_idempotency_conflict(
    banking_client,
    db_session,
    banking_data,
    customer_headers,
    payload
):

    first = banking_client.post(
        TRANSFER_URL,
        json=payload,
        headers=customer_headers
    )

    assert first.status_code == 201

    response = banking_client.post(
        TRANSFER_URL,
        json={
            **payload,
            "amount": "6000.00"
        },
        headers=customer_headers
    )

    assert response.status_code == 409

    assert count_transactions(
        db_session,
        banking_data["customer_id"]
    ) == 1


def test_idempotency_is_customer_scoped(
    banking_client,
    db_session,
    banking_data,
    customer_headers,
    payload
):

    first = banking_client.post(
        TRANSFER_URL,
        json=payload,
        headers=customer_headers
    )

    second = banking_client.post(
        TRANSFER_URL,
        json={
            **payload,
            "source_account_id": str(
                banking_data["destination_id"]
            ),
            "beneficiary_id": str(
                banking_data["reverse_beneficiary_id"]
            )
        },
        headers=auth_headers(
            banking_data["recipient_id"]
        )
    )

    assert first.status_code == 201
    assert second.status_code == 201

    assert first.json()["id"] != second.json()["id"]

    assert count_transactions(
        db_session,
        banking_data["customer_id"]
    ) == 1

    assert count_transactions(
        db_session,
        banking_data["recipient_id"]
    ) == 1


# --------------------------------------------------
# Financial business rules
# --------------------------------------------------

@pytest.mark.parametrize(
    "amount",
    ["100000.01", "200000.00"]
)
def test_insufficient_balance(
    banking_client,
    db_session,
    banking_data,
    customer_headers,
    payload,
    amount
):

    response = banking_client.post(
        TRANSFER_URL,
        json={
            **payload,
            "amount": amount
        },
        headers=customer_headers
    )

    assert response.status_code == 400

    assert count_transactions(
        db_session,
        banking_data["customer_id"]
    ) == 0


@pytest.mark.parametrize(
    "account_key",
    ["source_id", "destination_id"]
)
def test_frozen_account(
    banking_client,
    db_session,
    banking_data,
    customer_headers,
    payload,
    account_key
):

    with db_session.begin():

        account = db_session.get(
            Account,
            banking_data[account_key]
        )

        account.status = AccountStatus.FROZEN.value

    response = banking_client.post(
        TRANSFER_URL,
        json=payload,
        headers=customer_headers
    )

    assert response.status_code == 400

    assert count_transactions(
        db_session,
        banking_data["customer_id"]
    ) == 0


def test_inactive_beneficiary(
    banking_client,
    db_session,
    banking_data,
    customer_headers,
    payload
):

    with db_session.begin():

        beneficiary = db_session.get(
            Beneficiary,
            banking_data["beneficiary_id"]
        )

        beneficiary.is_active = False

    response = banking_client.post(
        TRANSFER_URL,
        json=payload,
        headers=customer_headers
    )

    assert response.status_code == 404

    assert count_transactions(
        db_session,
        banking_data["customer_id"]
    ) == 0


@pytest.mark.parametrize(
    "field, foreign_key",
    [
        ("source_account_id", "destination_id"),
        ("beneficiary_id", "reverse_beneficiary_id")
    ]
)
def test_foreign_transfer_resources(
    banking_client,
    db_session,
    banking_data,
    customer_headers,
    payload,
    field,
    foreign_key
):

    response = banking_client.post(
        TRANSFER_URL,
        json={
            **payload,
            field: str(banking_data[foreign_key])
        },
        headers=customer_headers
    )

    assert response.status_code == 404

    assert count_transactions(
        db_session,
        banking_data["customer_id"]
    ) == 0


# --------------------------------------------------
# Real transaction history
# --------------------------------------------------

def test_empty_history(
    banking_client,
    customer_headers
):

    response = banking_client.get(
        BASE_URL,
        headers=customer_headers
    )

    assert response.status_code == 200

    assert response.json() == {
        "transactions": [],
        "total": 0,
        "limit": 20,
        "offset": 0
    }


def test_history_contains_created_transfer(
    banking_client,
    customer_headers,
    create_transfer
):

    transaction = create_transfer()

    response = banking_client.get(
        BASE_URL,
        headers=customer_headers
    )

    assert response.status_code == 200

    data = response.json()

    assert data["total"] == 1

    assert data["transactions"][0]["id"] == (
        transaction["id"]
    )

    assert "no-store" in (
        response.headers["Cache-Control"]
    )


def test_history_pagination(
    banking_client,
    customer_headers,
    create_transfer
):

    created = [
        create_transfer()
        for _ in range(5)
    ]

    returned_ids = []

    for offset in (0, 2, 4):

        response = banking_client.get(
            BASE_URL,
            params={
                "limit": 2,
                "offset": offset
            },
            headers=customer_headers
        )

        assert response.status_code == 200

        data = response.json()

        assert data["total"] == 5
        assert data["limit"] == 2
        assert data["offset"] == offset

        returned_ids.extend(
            transaction["id"]
            for transaction in data["transactions"]
        )

    assert len(returned_ids) == 5

    assert set(returned_ids) == {
        transaction["id"]
        for transaction in created
    }


def test_empty_page_preserves_total(
    banking_client,
    customer_headers,
    create_transfer
):

    create_transfer()

    response = banking_client.get(
        BASE_URL,
        params={
            "limit": 10,
            "offset": 100
        },
        headers=customer_headers
    )

    assert response.status_code == 200

    assert response.json()["transactions"] == []

    assert response.json()["total"] == 1


def test_history_excludes_foreign_transactions(
    banking_client,
    banking_data,
    create_transfer
):

    create_transfer()

    response = banking_client.get(
        BASE_URL,
        headers=auth_headers(
            banking_data["recipient_id"]
        )
    )

    assert response.status_code == 200

    assert response.json()["total"] == 0

    assert response.json()["transactions"] == []


# --------------------------------------------------
# Transaction details and ownership
# --------------------------------------------------

def test_transaction_details(
    banking_client,
    customer_headers,
    create_transfer
):

    transaction = create_transfer()

    response = banking_client.get(
        f"{BASE_URL}/{transaction['id']}",
        headers=customer_headers
    )

    assert response.status_code == 200

    assert response.json() == transaction


def test_foreign_transaction_access(
    banking_client,
    banking_data,
    create_transfer
):

    transaction = create_transfer()

    response = banking_client.get(
        f"{BASE_URL}/{transaction['id']}",
        headers=auth_headers(
            banking_data["recipient_id"]
        )
    )

    assert response.status_code == 404

    assert "no-store" in (
        response.headers["Cache-Control"]
    )


def test_missing_transaction(
    banking_client,
    customer_headers
):

    response = banking_client.get(
        f"{BASE_URL}/{uuid4()}",
        headers=customer_headers
    )

    assert response.status_code == 404


@pytest.mark.parametrize(
    "target_status",
    [
        TransactionStatus.PENDING_REVIEW,
        TransactionStatus.APPROVED,
        TransactionStatus.REJECTED,
        TransactionStatus.FAILED
    ]
)
def test_latest_persisted_status(
    banking_client,
    db_session,
    customer_headers,
    create_transfer,
    target_status
):

    from uuid import UUID

    transaction = create_transfer()

    transaction_id = UUID(
        transaction["id"]
    )

    # Internal test-only status transition.
    # No public approval endpoint is introduced.

    with db_session.begin():

        TransactionRepository(
            db_session
        ).update_status(
            transaction_id=transaction_id,
            target_status=target_status,
            failure_code=(
                "VALIDATION_FAILED"
                if target_status == TransactionStatus.FAILED
                else None
            )
        )

    response = banking_client.get(
        f"{BASE_URL}/{transaction_id}",
        headers=customer_headers
    )

    assert response.status_code == 200

    assert response.json()["status"] == (
        target_status.value
    )


# --------------------------------------------------
# Shared endpoint invocation helper
# --------------------------------------------------

def invoke_endpoint(
    client,
    operation,
    headers,
    payload
):

    if operation == "initiate":

        return client.post(
            TRANSFER_URL,
            json=payload,
            headers=headers
        )

    if operation == "history":

        return client.get(
            BASE_URL,
            headers=headers
        )

    return client.get(
        f"{BASE_URL}/{uuid4()}",
        headers=headers
    )


# --------------------------------------------------
# Real JWT authentication enforcement
# --------------------------------------------------

@pytest.mark.parametrize(
    "operation",
    ["initiate", "history", "details"]
)
@pytest.mark.parametrize(
    "token_type",
    ["missing", "invalid"]
)
def test_invalid_authentication(
    banking_client,
    payload,
    operation,
    token_type
):

    headers = TRUSTED_HEADERS.copy()

    if token_type == "invalid":

        headers["Authorization"] = (
            "Bearer invalid-token"
        )

    response = invoke_endpoint(
        banking_client,
        operation,
        headers,
        payload
    )

    assert response.status_code == 401

    assert response.headers[
        "WWW-Authenticate"
    ] == "Bearer"

    assert "no-store" in (
        response.headers["Cache-Control"]
    )


def test_expired_access_token(
    banking_client,
    banking_data
):

    valid_token = create_access_token(
        banking_data["customer_id"]
    )

    claims = jwt.decode(
        valid_token,
        options={"verify_signature": False}
    )

    expired_at = (
        datetime.now(timezone.utc)
        - timedelta(hours=1)
    )

    original_lifetime = (
        claims["exp"] - claims["iat"]
    )

    claims["exp"] = int(
        expired_at.timestamp()
    )

    claims["iat"] = (
        claims["exp"] - original_lifetime
    )

    claims["nbf"] = claims["iat"]

    secret = settings.jwt_secret_key

    if hasattr(secret, "get_secret_value"):

        secret = secret.get_secret_value()

    expired_token = jwt.encode(
        claims,
        secret,
        algorithm="HS256"
    )

    response = banking_client.get(
        BASE_URL,
        headers={
            "Authorization": f"Bearer {expired_token}"
        }
    )

    assert response.status_code == 401


@pytest.mark.parametrize(
    "change",
    ["inactive", "disabled"]
)
def test_inactive_or_disabled_customer(
    banking_client,
    db_session,
    banking_data,
    customer_headers,
    change
):

    with db_session.begin():

        user = db_session.get(
            User,
            banking_data["customer_id"]
        )

        if change == "inactive":

            user.is_active = False

        else:

            user.password_hash = "!LOGIN_DISABLED"

    response = banking_client.get(
        BASE_URL,
        headers=customer_headers
    )

    assert response.status_code == 401


# --------------------------------------------------
# Real role-based authorization
# --------------------------------------------------

@pytest.mark.parametrize(
    "role_key",
    ["reviewer_id", "admin_id"]
)
@pytest.mark.parametrize(
    "operation",
    ["initiate", "history", "details"]
)
def test_non_customer_permissions(
    banking_client,
    banking_data,
    db_session,
    payload,
    role_key,
    operation
):

    response = invoke_endpoint(
        banking_client,
        operation,
        auth_headers(banking_data[role_key]),
        payload
    )

    assert response.status_code == 403

    assert count_transactions(
        db_session,
        banking_data["customer_id"]
    ) == 0


# --------------------------------------------------
# CSRF and trusted-origin protection
# --------------------------------------------------

@pytest.mark.parametrize(
    "change",
    [
        "missing_origin",
        "missing_csrf",
        "untrusted_origin",
        "invalid_csrf"
    ]
)
def test_real_csrf_protection(
    banking_client,
    db_session,
    banking_data,
    customer_headers,
    payload,
    change
):

    headers = customer_headers.copy()

    if change == "missing_origin":

        headers.pop("Origin")

    elif change == "missing_csrf":

        headers.pop("X-CSRF-Protection")

    elif change == "untrusted_origin":

        headers["Origin"] = (
            "https://untrusted.example.com"
        )

    else:

        headers["X-CSRF-Protection"] = "0"

    response = banking_client.post(
        TRANSFER_URL,
        json=payload,
        headers=headers
    )

    assert response.status_code == 403

    assert count_transactions(
        db_session,
        banking_data["customer_id"]
    ) == 0


# --------------------------------------------------
# Sensitive request validation
# --------------------------------------------------

@pytest.mark.parametrize(
    "field, value",
    [
        ("amount", "10.001"),
        ("amount", 100.50),
        ("status", "APPROVED"),
        ("risk_score", 0)
    ]
)
def test_invalid_request_protection(
    banking_client,
    db_session,
    banking_data,
    customer_headers,
    payload,
    field,
    value
):

    response = banking_client.post(
        TRANSFER_URL,
        json={
            **payload,
            field: value
        },
        headers=customer_headers
    )

    assert response.status_code == 422

    error = response.json()["error"]

    assert error["message"] == (
        "Invalid transaction request."
    )

    assert error["details"] == []

    assert "no-store" in (
        response.headers["Cache-Control"]
    )

    assert count_transactions(
        db_session,
        banking_data["customer_id"]
    ) == 0


# --------------------------------------------------
# Public execution boundary
# --------------------------------------------------

@pytest.mark.parametrize(
    "action",
    ["approve", "execute"]
)
def test_no_public_approval_or_execution(
    banking_client,
    db_session,
    banking_data,
    customer_headers,
    create_transfer,
    action
):

    from uuid import UUID

    transaction = create_transfer()

    response = banking_client.post(
        f"{BASE_URL}/{transaction['id']}/{action}",
        headers=customer_headers
    )

    assert response.status_code == 404

    with db_session.begin():

        persisted = db_session.get(
            Transaction,
            UUID(transaction["id"]),
            populate_existing=True
        )

        assert persisted.status == (
            TransactionStatus.PENDING.value
        )

    assert read_balances(
        db_session,
        banking_data
    ) == (
        Decimal("100000.00"),
        Decimal("50000.00")
    )


def test_sensitive_response_fields_excluded(
    banking_client,
    customer_headers,
    create_transfer
):

    transaction = create_transfer()

    response = banking_client.get(
        f"{BASE_URL}/{transaction['id']}",
        headers=customer_headers
    )

    assert response.status_code == 200

    data = response.json()

    assert "initiated_by" not in data
    assert "destination_account_id" not in data
    assert "idempotency_key" not in data
    assert "failure_code" not in data