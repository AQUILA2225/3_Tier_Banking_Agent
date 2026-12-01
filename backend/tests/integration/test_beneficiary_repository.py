from decimal import Decimal
from uuid import uuid4

import pytest

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.models import (
    User,
    UserRole,
    Account,
    AccountType,
    AccountStatus,
    Beneficiary
)

from app.repositories.beneficiary_repository import (
    BeneficiaryRepository
)


pytestmark = pytest.mark.integration


@pytest.fixture
def repository(db_session):
    return BeneficiaryRepository(db_session)


# Test customers and accounts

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

    db_session.add_all([customer_a, customer_b])
    db_session.flush()

    prefix = str(
        uuid4().int % (10 ** 17)
    ).zfill(17)

    def create_account(owner_id, suffix):

        account = Account(
            user_id=owner_id,
            account_number=f"{prefix}{suffix}",
            account_type=AccountType.SAVINGS.value,
            balance=Decimal("50000.00"),
            currency="INR",
            status=AccountStatus.ACTIVE.value
        )

        db_session.add(account)
        db_session.flush()

        return account

    return {
        "customer_a": customer_a,
        "customer_b": customer_b,
        "account_a": create_account(
            customer_a.id, "001"
        ),
        "account_b1": create_account(
            customer_b.id, "002"
        ),
        "account_b2": create_account(
            customer_b.id, "003"
        )
    }


@pytest.fixture
def beneficiary(repository, banking_data):

    return repository.create(
        user_id=banking_data["customer_a"].id,
        account_id=banking_data["account_b1"].id,
        nickname="Family Account"
    )


# --------------------------------------------------
# Beneficiary creation
# --------------------------------------------------

def test_create_beneficiary(
    beneficiary,
    banking_data
):

    assert beneficiary.id is not None

    assert beneficiary.user_id == (
        banking_data["customer_a"].id
    )

    assert beneficiary.account_id == (
        banking_data["account_b1"].id
    )

    assert beneficiary.nickname == "Family Account"

    assert beneficiary.is_active is True

    assert beneficiary.created_at is not None


def test_duplicate_beneficiary_constraint(
    repository,
    beneficiary,
    db_session
):

    with pytest.raises(IntegrityError):

        with db_session.begin_nested():

            repository.create(
                user_id=beneficiary.user_id,
                account_id=beneficiary.account_id,
                nickname="Duplicate Account"
            )


# --------------------------------------------------
# Ownership-aware retrieval
# --------------------------------------------------

def test_get_owned_beneficiary(
    repository,
    beneficiary
):

    result = repository.get_by_id_and_user_id(
        beneficiary.id,
        beneficiary.user_id
    )

    assert result is not None
    assert result.id == beneficiary.id


def test_wrong_owner_rejected(
    repository,
    beneficiary,
    banking_data
):

    result = repository.get_by_id_and_user_id(
        beneficiary.id,
        banking_data["customer_b"].id
    )

    assert result is None


def test_missing_beneficiary(repository):

    result = repository.get_by_id_and_user_id(
        uuid4(),
        uuid4()
    )

    assert result is None


def test_inactive_beneficiary_hidden(
    repository,
    beneficiary
):

    repository.deactivate(beneficiary)

    result = repository.get_by_id_and_user_id(
        beneficiary.id,
        beneficiary.user_id
    )

    assert result is None


def test_include_inactive_beneficiary(
    repository,
    beneficiary
):

    repository.deactivate(beneficiary)

    result = repository.get_by_id_and_user_id(
        beneficiary.id,
        beneficiary.user_id,
        active_only=False
    )

    assert result is not None
    assert result.is_active is False


def test_owned_beneficiary_for_update(
    repository,
    beneficiary
):

    result = repository.get_by_id_and_user_id(
        beneficiary.id,
        beneficiary.user_id,
        for_update=True
    )

    assert result is not None
    assert result.id == beneficiary.id


# --------------------------------------------------
# Duplicate lookup
# --------------------------------------------------

@pytest.mark.parametrize("is_active", [True, False])
def test_get_by_user_and_account(
    repository,
    beneficiary,
    is_active
):

    if not is_active:
        repository.deactivate(beneficiary)

    result = repository.get_by_user_and_account(
        beneficiary.user_id,
        beneficiary.account_id,
        for_update=True
    )

    assert result is not None
    assert result.id == beneficiary.id
    assert result.is_active is is_active


def test_missing_user_account_pair(repository):

    result = repository.get_by_user_and_account(
        uuid4(),
        uuid4()
    )

    assert result is None


# --------------------------------------------------
# Beneficiary listing
# --------------------------------------------------

def test_list_active_beneficiaries(
    repository,
    beneficiary,
    banking_data
):

    inactive = repository.create(
        user_id=banking_data["customer_a"].id,
        account_id=banking_data["account_b2"].id,
        nickname="Inactive Recipient"
    )

    repository.deactivate(inactive)

    foreign = repository.create(
        user_id=banking_data["customer_b"].id,
        account_id=banking_data["account_a"].id,
        nickname="Foreign Beneficiary"
    )

    results = repository.list_active_by_user_id(
        banking_data["customer_a"].id
    )

    result_ids = [item.id for item in results]

    assert result_ids == [beneficiary.id]
    assert inactive.id not in result_ids
    assert foreign.id not in result_ids


def test_empty_beneficiary_list(repository):

    results = repository.list_active_by_user_id(
        uuid4()
    )

    assert results == []


def test_deterministic_listing_order(
    repository,
    beneficiary,
    banking_data
):

    second = repository.create(
        user_id=beneficiary.user_id,
        account_id=banking_data["account_b2"].id,
        nickname="Second Recipient"
    )

    results = repository.list_active_by_user_id(
        beneficiary.user_id
    )

    expected = sorted(
        [beneficiary, second],
        key=lambda item: (item.created_at, item.id)
    )

    assert [item.id for item in results] == [
        item.id for item in expected
    ]


# --------------------------------------------------
# Beneficiary updates
# --------------------------------------------------

def test_update_nickname(
    repository,
    beneficiary,
    db_session
):

    original_id = beneficiary.id
    original_account_id = beneficiary.account_id
    original_user_id = beneficiary.user_id

    repository.update_nickname(
        beneficiary,
        "Updated Recipient"
    )

    db_session.refresh(beneficiary)

    assert beneficiary.nickname == "Updated Recipient"
    assert beneficiary.id == original_id
    assert beneficiary.account_id == original_account_id
    assert beneficiary.user_id == original_user_id
    assert beneficiary.is_active is True


def test_soft_delete_preserves_record(
    repository,
    beneficiary,
    db_session
):

    beneficiary_id = beneficiary.id

    repository.deactivate(beneficiary)

    result = db_session.scalar(
        select(Beneficiary).where(
            Beneficiary.id == beneficiary_id
        )
    )

    assert result is not None
    assert result.is_active is False


def test_reactivate_existing_beneficiary(
    repository,
    beneficiary,
    db_session
):

    original_id = beneficiary.id
    original_created_at = beneficiary.created_at

    repository.deactivate(beneficiary)

    result = repository.reactivate(
        beneficiary,
        nickname="Reactivated Recipient"
    )

    db_session.refresh(result)

    assert result.id == original_id
    assert result.created_at == original_created_at
    assert result.is_active is True
    assert result.nickname == "Reactivated Recipient"


def test_inactive_duplicate_constraint(
    repository,
    beneficiary,
    db_session
):

    repository.deactivate(beneficiary)

    with pytest.raises(IntegrityError):

        with db_session.begin_nested():

            repository.create(
                user_id=beneficiary.user_id,
                account_id=beneficiary.account_id,
                nickname="Duplicate Inactive Recipient"
            )


def test_mutations_preserve_account_balances(
    repository,
    beneficiary,
    banking_data,
    db_session
):

    repository.update_nickname(
        beneficiary,
        "Updated Recipient"
    )

    repository.deactivate(beneficiary)

    repository.reactivate(
        beneficiary,
        nickname="Restored Recipient"
    )

    for key in ["account_a", "account_b1", "account_b2"]:

        account = banking_data[key]

        db_session.refresh(account)

        assert account.balance == Decimal("50000.00")