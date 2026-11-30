from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import uuid4

import pytest

from app.models import (
    User,
    UserRole,
    Account,
    AccountType,
    AccountStatus
)

from app.repositories.account_repository import (
    AccountRepository
)


pytestmark = pytest.mark.integration


# --------------------------------------------------
# Repository fixture
# --------------------------------------------------

@pytest.fixture
def repository(db_session):

    return AccountRepository(db_session)


# --------------------------------------------------
# Test customers and accounts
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

    db_session.add_all([
        customer_a,
        customer_b
    ])

    db_session.flush()

    now = datetime.now(timezone.utc)

    prefix = str(uuid4().int % (10 ** 17)).zfill(17)

    account_a1 = Account(
        user_id=customer_a.id,
        account_number=f"{prefix}001",
        account_type=AccountType.SAVINGS.value,
        balance=Decimal("100000.00"),
        currency="INR",
        status=AccountStatus.ACTIVE.value,
        created_at=now,
        updated_at=now
    )

    account_a2 = Account(
        user_id=customer_a.id,
        account_number=f"{prefix}002",
        account_type=AccountType.CURRENT.value,
        balance=Decimal("25000.00"),
        currency="INR",
        status=AccountStatus.FROZEN.value,
        created_at=now + timedelta(seconds=1),
        updated_at=now + timedelta(seconds=1)
    )

    account_b1 = Account(
        user_id=customer_b.id,
        account_number=f"{prefix}003",
        account_type=AccountType.SAVINGS.value,
        balance=Decimal("50000.00"),
        currency="INR",
        status=AccountStatus.ACTIVE.value,
        created_at=now,
        updated_at=now
    )

    db_session.add_all([
        account_a1,
        account_a2,
        account_b1
    ])

    db_session.flush()

    return {
        "customer_a": customer_a,
        "customer_b": customer_b,
        "account_a1": account_a1,
        "account_a2": account_a2,
        "account_b1": account_b1
    }


# --------------------------------------------------
# Account ID lookup
# --------------------------------------------------

def test_get_by_id(repository, banking_data):

    account = banking_data["account_a1"]

    result = repository.get_by_id(account.id)

    assert result is not None

    assert result.id == account.id

    assert result.balance == Decimal("100000.00")


def test_get_by_id_not_found(repository):

    result = repository.get_by_id(uuid4())

    assert result is None


def test_get_by_id_for_update(
    repository,
    banking_data
):

    account = banking_data["account_a1"]

    result = repository.get_by_id(
        account.id,
        for_update=True
    )

    assert result is not None

    assert result.id == account.id


# --------------------------------------------------
# Account number lookup
# --------------------------------------------------

def test_get_by_account_number(
    repository,
    banking_data
):

    account = banking_data["account_a1"]

    result = repository.get_by_account_number(
        account.account_number
    )

    assert result is not None

    assert result.id == account.id


def test_get_by_account_number_not_found(
    repository
):

    result = repository.get_by_account_number(
        "nonexistent"
    )

    assert result is None


def test_get_by_account_number_for_update(
    repository,
    banking_data
):

    account = banking_data["account_a1"]

    result = repository.get_by_account_number(
        account.account_number,
        for_update=True
    )

    assert result is not None

    assert result.id == account.id


# --------------------------------------------------
# Customer-specific account listing
# --------------------------------------------------

def test_list_accounts_by_user_id(
    repository,
    banking_data
):

    customer = banking_data["customer_a"]

    accounts = repository.list_by_user_id(
        customer.id
    )

    assert len(accounts) == 2

    assert all(
        account.user_id == customer.id
        for account in accounts
    )


def test_list_accounts_excludes_other_customers(
    repository,
    banking_data
):

    customer = banking_data["customer_a"]

    other_account = banking_data["account_b1"]

    accounts = repository.list_by_user_id(
        customer.id
    )

    account_ids = [
        account.id
        for account in accounts
    ]

    assert other_account.id not in account_ids


def test_list_accounts_returns_empty_list(
    repository
):

    accounts = repository.list_by_user_id(
        uuid4()
    )

    assert accounts == []


def test_list_accounts_ordered_by_creation(
    repository,
    banking_data
):

    customer = banking_data["customer_a"]

    accounts = repository.list_by_user_id(
        customer.id
    )

    assert [account.id for account in accounts] == [
        banking_data["account_a1"].id,
        banking_data["account_a2"].id
    ]


def test_list_accounts_includes_frozen_accounts(
    repository,
    banking_data
):

    customer = banking_data["customer_a"]

    accounts = repository.list_by_user_id(
        customer.id
    )

    statuses = {
        account.status
        for account in accounts
    }

    assert AccountStatus.ACTIVE.value in statuses

    assert AccountStatus.FROZEN.value in statuses


# --------------------------------------------------
# Ownership-aware account lookup
# --------------------------------------------------

def test_get_owned_account(
    repository,
    banking_data
):

    customer = banking_data["customer_a"]

    account = banking_data["account_a1"]

    result = repository.get_by_id_and_user_id(
        account.id,
        customer.id
    )

    assert result is not None

    assert result.id == account.id


def test_get_account_with_wrong_owner(
    repository,
    banking_data
):

    customer = banking_data["customer_b"]

    account = banking_data["account_a1"]

    result = repository.get_by_id_and_user_id(
        account.id,
        customer.id
    )

    assert result is None


def test_get_owned_account_not_found(
    repository,
    banking_data
):

    customer = banking_data["customer_a"]

    result = repository.get_by_id_and_user_id(
        uuid4(),
        customer.id
    )

    assert result is None


def test_get_owned_account_for_update(
    repository,
    banking_data
):

    customer = banking_data["customer_a"]

    account = banking_data["account_a1"]

    result = repository.get_by_id_and_user_id(
        account.id,
        customer.id,
        for_update=True
    )

    assert result is not None

    assert result.id == account.id


# --------------------------------------------------
# Account number existence
# --------------------------------------------------

def test_existing_account_number(
    repository,
    banking_data
):

    account = banking_data["account_a1"]

    result = repository.exists_by_account_number(
        account.account_number
    )

    assert result is True


def test_nonexistent_account_number(
    repository
):

    result = repository.exists_by_account_number(
        "nonexistent"
    )

    assert result is False