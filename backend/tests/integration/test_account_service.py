from decimal import Decimal
from uuid import uuid4

import pytest

from app.core.exceptions import NotFoundException

from app.models import (
    User,
    UserRole,
    Account,
    AccountType,
    AccountStatus
)

from app.schemas.account import (
    AccountResponse,
    AccountBalanceResponse,
    AccountListResponse
)

from app.services.account_service import AccountService


pytestmark = pytest.mark.integration


# --------------------------------------------------
# Service fixture
# --------------------------------------------------

@pytest.fixture
def service(db_session):

    return AccountService(db_session)


# --------------------------------------------------
# Test banking data
# --------------------------------------------------

@pytest.fixture
def banking_data(db_session):

    unique_id = uuid4().hex

    customer_a = User(
        full_name="Test Customer A",
        email=f"customer-a-{unique_id}@example.com",
        password_hash="!LOGIN_DISABLED",
        role=UserRole.CUSTOMER.value,
        is_active=True
    )

    customer_b = User(
        full_name="Test Customer B",
        email=f"customer-b-{unique_id}@example.com",
        password_hash="!LOGIN_DISABLED",
        role=UserRole.CUSTOMER.value,
        is_active=True
    )

    customer_c = User(
        full_name="Test Customer C",
        email=f"customer-c-{unique_id}@example.com",
        password_hash="!LOGIN_DISABLED",
        role=UserRole.CUSTOMER.value,
        is_active=True
    )

    db_session.add_all([
        customer_a,
        customer_b,
        customer_c
    ])

    db_session.flush()

    prefix = str(
        uuid4().int % (10 ** 17)
    ).zfill(17)

    active_account = Account(
        user_id=customer_a.id,
        account_number=f"{prefix}001",
        account_type=AccountType.SAVINGS.value,
        balance=Decimal("100000.00"),
        currency="INR",
        status=AccountStatus.ACTIVE.value
    )

    frozen_account = Account(
        user_id=customer_a.id,
        account_number=f"{prefix}002",
        account_type=AccountType.CURRENT.value,
        balance=Decimal("25000.00"),
        currency="INR",
        status=AccountStatus.FROZEN.value
    )

    closed_account = Account(
        user_id=customer_a.id,
        account_number=f"{prefix}003",
        account_type=AccountType.SAVINGS.value,
        balance=Decimal("0.00"),
        currency="INR",
        status=AccountStatus.CLOSED.value
    )

    other_account = Account(
        user_id=customer_b.id,
        account_number=f"{prefix}004",
        account_type=AccountType.SAVINGS.value,
        balance=Decimal("50000.00"),
        currency="INR",
        status=AccountStatus.ACTIVE.value
    )

    db_session.add_all([
        active_account,
        frozen_account,
        closed_account,
        other_account
    ])

    db_session.flush()

    data = {
        "customer_a": customer_a.id,
        "customer_b": customer_b.id,
        "customer_c": customer_c.id,
        "active_account": active_account.id,
        "frozen_account": frozen_account.id,
        "closed_account": closed_account.id,
        "other_account": other_account.id
    }

    db_session.commit()

    return data


# --------------------------------------------------
# Account listing
# --------------------------------------------------

def test_list_customer_accounts(
    service,
    banking_data
):

    response = service.list_accounts(
        banking_data["customer_a"]
    )

    assert isinstance(
        response,
        AccountListResponse
    )

    assert response.total == 3

    account_ids = {
        account.id
        for account in response.accounts
    }

    assert account_ids == {
        banking_data["active_account"],
        banking_data["frozen_account"],
        banking_data["closed_account"]
    }

    assert banking_data["other_account"] not in account_ids


def test_customer_without_accounts(
    service,
    banking_data
):

    response = service.list_accounts(
        banking_data["customer_c"]
    )

    assert response.total == 0

    assert response.accounts == ()


# --------------------------------------------------
# Account retrieval
# --------------------------------------------------

@pytest.mark.parametrize(
    "account_key, expected_status",
    [
        ("active_account", AccountStatus.ACTIVE),
        ("frozen_account", AccountStatus.FROZEN),
        ("closed_account", AccountStatus.CLOSED)
    ]
)
def test_get_owned_account_by_status(
    service,
    banking_data,
    account_key,
    expected_status
):

    response = service.get_account(
        user_id=banking_data["customer_a"],
        account_id=banking_data[account_key]
    )

    assert isinstance(
        response,
        AccountResponse
    )

    assert response.id == banking_data[account_key]

    assert response.status == expected_status


# --------------------------------------------------
# Balance retrieval
# --------------------------------------------------

def test_get_account_balance(
    service,
    banking_data
):

    response = service.get_balance(
        user_id=banking_data["customer_a"],
        account_id=banking_data["active_account"]
    )

    assert isinstance(
        response,
        AccountBalanceResponse
    )

    assert response.balance == Decimal("100000.00")

    assert response.currency == "INR"

    assert response.status == AccountStatus.ACTIVE

    assert response.model_dump(mode="json")[
        "balance"
    ] == "100000.00"


# --------------------------------------------------
# Ownership enforcement
# --------------------------------------------------

@pytest.mark.parametrize(
    "method_name",
    ["get_account", "get_balance"]
)
@pytest.mark.parametrize(
    "account_kind",
    ["foreign", "missing"]
)
def test_unauthorized_account_access(
    service,
    banking_data,
    method_name,
    account_kind
):

    account_id = (
        banking_data["other_account"]
        if account_kind == "foreign"
        else uuid4()
    )

    method = getattr(
        service,
        method_name
    )

    with pytest.raises(NotFoundException) as exc_info:

        method(
            user_id=banking_data["customer_a"],
            account_id=account_id
        )

    assert exc_info.value.status_code == 404

    assert exc_info.value.message == (
        "Account not found."
    )


# --------------------------------------------------
# Secure serialization
# --------------------------------------------------

def test_internal_fields_are_excluded(
    service,
    banking_data
):

    response = service.get_account(
        user_id=banking_data["customer_a"],
        account_id=banking_data["active_account"]
    )

    data = response.model_dump()

    assert set(data) == {
        "id",
        "account_number",
        "account_type",
        "balance",
        "currency",
        "status",
        "created_at",
        "updated_at"
    }


# --------------------------------------------------
# Transaction management
# --------------------------------------------------

def test_session_reusable_after_failed_lookup(
    service,
    banking_data,
    db_session
):

    with pytest.raises(NotFoundException):

        service.get_account(
            user_id=banking_data["customer_a"],
            account_id=uuid4()
        )

    assert db_session.in_transaction() is False

    response = service.get_account(
        user_id=banking_data["customer_a"],
        account_id=banking_data["active_account"]
    )

    assert response.id == banking_data["active_account"]

    assert db_session.in_transaction() is False


def test_read_operations_preserve_account_balance(
    service,
    banking_data,
    db_session
):

    user_id = banking_data["customer_a"]

    account_id = banking_data["active_account"]

    service.list_accounts(user_id)

    service.get_account(
        user_id=user_id,
        account_id=account_id
    )

    service.get_balance(
        user_id=user_id,
        account_id=account_id
    )

    assert db_session.in_transaction() is False

    db_session.expire_all()

    with db_session.begin():

        account = db_session.get(
            Account,
            account_id
        )

        assert account is not None

        assert account.balance == Decimal("100000.00")

        assert account.status == AccountStatus.ACTIVE.value