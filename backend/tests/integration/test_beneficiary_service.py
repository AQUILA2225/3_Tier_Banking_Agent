from decimal import Decimal
from uuid import uuid4

import pytest

from sqlalchemy import select, func

from app.core.exceptions import (
    BadRequestException,
    ConflictException,
    NotFoundException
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

from app.schemas.beneficiary import (
    BeneficiaryCreateRequest,
    BeneficiaryUpdateRequest
)

from app.services.beneficiary_service import BeneficiaryService


pytestmark = pytest.mark.integration


@pytest.fixture
def service(db_session):
    return BeneficiaryService(db_session)


@pytest.fixture
def banking_data(db_session):

    def create_user():

        user = User(
            full_name="Test Customer",
            email=f"customer-{uuid4().hex}@example.com",
            password_hash="!LOGIN_DISABLED",
            role=UserRole.CUSTOMER.value,
            is_active=True
        )

        db_session.add(user)
        db_session.flush()

        return user

    customer_a = create_user()
    customer_b = create_user()

    prefix = str(
        uuid4().int % (10 ** 17)
    ).zfill(17)

    def create_account(owner_id, suffix, status):

        account = Account(
            user_id=owner_id,
            account_number=f"{prefix}{suffix}",
            account_type=AccountType.SAVINGS.value,
            balance=Decimal("50000.00"),
            currency="INR",
            status=status.value
        )

        if status == AccountStatus.CLOSED:
            account.balance = Decimal("0.00")

        db_session.add(account)
        db_session.flush()

        return account

    own = create_account(
        customer_a.id, "001", AccountStatus.ACTIVE
    )

    recipient = create_account(
        customer_b.id, "002", AccountStatus.ACTIVE
    )

    frozen = create_account(
        customer_b.id, "003", AccountStatus.FROZEN
    )

    closed = create_account(
        customer_b.id, "004", AccountStatus.CLOSED
    )

    data = {
        "customer_a": customer_a.id,
        "customer_b": customer_b.id,
        "own": own.account_number,
        "recipient": recipient.account_number,
        "recipient_id": recipient.id,
        "frozen": frozen.account_number,
        "closed": closed.account_number
    }

    db_session.commit()

    return data


@pytest.fixture
def create_request(banking_data):

    return BeneficiaryCreateRequest(
        account_number=banking_data["recipient"],
        nickname="Family Account"
    )


@pytest.fixture
def beneficiary(service, banking_data, create_request):

    return service.create_beneficiary(
        banking_data["customer_a"],
        create_request
    )


# --------------------------------------------------
# Creation and secure serialization
# --------------------------------------------------

def test_create_beneficiary(
    beneficiary,
    banking_data
):

    assert beneficiary.id is not None
    assert beneficiary.nickname == "Family Account"
    assert beneficiary.is_active is True

    assert beneficiary.masked_account_number == (
        "*" * 16 + banking_data["recipient"][-4:]
    )


def test_sensitive_fields_excluded(beneficiary):

    assert set(beneficiary.model_dump()) == {
        "id",
        "nickname",
        "masked_account_number",
        "is_active",
        "created_at"
    }


# --------------------------------------------------
# Recipient validation
# --------------------------------------------------

@pytest.mark.parametrize(
    "account_key",
    ["own", "frozen", "closed"]
)
def test_invalid_recipient(
    service,
    banking_data,
    account_key
):

    request = BeneficiaryCreateRequest(
        account_number=banking_data[account_key],
        nickname="Invalid Recipient"
    )

    with pytest.raises(BadRequestException):

        service.create_beneficiary(
            banking_data["customer_a"],
            request
        )


def test_missing_recipient(
    service,
    banking_data
):

    request = BeneficiaryCreateRequest(
        account_number="0" * 20,
        nickname="Missing Recipient"
    )

    with pytest.raises(NotFoundException):

        service.create_beneficiary(
            banking_data["customer_a"],
            request
        )


# --------------------------------------------------
# Duplicate prevention and reactivation
# --------------------------------------------------

def test_duplicate_active_beneficiary(
    service,
    beneficiary,
    banking_data,
    create_request
):

    with pytest.raises(ConflictException):

        service.create_beneficiary(
            banking_data["customer_a"],
            create_request
        )


def test_reactivate_existing_beneficiary(
    service,
    beneficiary,
    banking_data,
    db_session
):

    user_id = banking_data["customer_a"]

    service.delete_beneficiary(
        user_id,
        beneficiary.id
    )

    request = BeneficiaryCreateRequest(
        account_number=banking_data["recipient"],
        nickname="Restored Recipient"
    )

    result = service.create_beneficiary(
        user_id,
        request
    )

    assert result.id == beneficiary.id
    assert result.created_at == beneficiary.created_at
    assert result.is_active is True
    assert result.nickname == "Restored Recipient"

    with db_session.begin():

        count = db_session.scalar(
            select(func.count())
            .select_from(Beneficiary)
            .where(
                Beneficiary.user_id == user_id,
                Beneficiary.account_id
                == banking_data["recipient_id"]
            )
        )

        assert count == 1


# --------------------------------------------------
# Beneficiary listing and retrieval
# --------------------------------------------------

def test_list_beneficiaries(
    service,
    beneficiary,
    banking_data
):

    result = service.list_beneficiaries(
        banking_data["customer_a"]
    )

    assert result.total == 1
    assert result.beneficiaries[0].id == beneficiary.id


def test_empty_beneficiary_list(
    service,
    beneficiary,
    banking_data
):

    result = service.list_beneficiaries(
        banking_data["customer_b"]
    )

    assert result.total == 0


def test_get_owned_beneficiary(
    service,
    beneficiary,
    banking_data
):

    result = service.get_beneficiary(
        banking_data["customer_a"],
        beneficiary.id
    )

    assert result.id == beneficiary.id


# --------------------------------------------------
# Ownership enforcement
# --------------------------------------------------

@pytest.mark.parametrize(
    "operation",
    ["get", "update", "delete"]
)
@pytest.mark.parametrize(
    "account_kind",
    ["foreign", "missing", "inactive"]
)
def test_beneficiary_access_rejected(
    service,
    beneficiary,
    banking_data,
    operation,
    account_kind
):

    user_id = banking_data["customer_a"]
    beneficiary_id = beneficiary.id

    if account_kind == "foreign":
        user_id = banking_data["customer_b"]

    elif account_kind == "missing":
        beneficiary_id = uuid4()

    else:
        service.delete_beneficiary(
            user_id,
            beneficiary_id
        )

    with pytest.raises(NotFoundException) as exc_info:

        if operation == "get":

            service.get_beneficiary(
                user_id,
                beneficiary_id
            )

        elif operation == "update":

            service.update_beneficiary(
                user_id,
                beneficiary_id,
                BeneficiaryUpdateRequest(
                    nickname="Unauthorized Update"
                )
            )

        else:

            service.delete_beneficiary(
                user_id,
                beneficiary_id
            )

    assert exc_info.value.status_code == 404
    assert exc_info.value.message == "Beneficiary not found."


# --------------------------------------------------
# Update and soft deletion
# --------------------------------------------------

def test_update_nickname(
    service,
    beneficiary,
    banking_data
):

    result = service.update_beneficiary(
        banking_data["customer_a"],
        beneficiary.id,
        BeneficiaryUpdateRequest(
            nickname="Updated Recipient"
        )
    )

    assert result.id == beneficiary.id
    assert result.nickname == "Updated Recipient"

    assert result.masked_account_number == (
        beneficiary.masked_account_number
    )


def test_soft_delete(
    service,
    beneficiary,
    banking_data,
    db_session
):

    user_id = banking_data["customer_a"]

    service.delete_beneficiary(
        user_id,
        beneficiary.id
    )

    result = service.list_beneficiaries(user_id)

    assert result.total == 0

    with db_session.begin():

        record = db_session.get(
            Beneficiary,
            beneficiary.id
        )

        assert record is not None
        assert record.is_active is False


# --------------------------------------------------
# Audit logging
# --------------------------------------------------

def test_mutation_audit_records(
    service,
    banking_data,
    create_request,
    db_session
):

    user_id = banking_data["customer_a"]
    request_id = uuid4()

    result = service.create_beneficiary(
        user_id,
        create_request,
        request_id=request_id
    )

    service.update_beneficiary(
        user_id,
        result.id,
        BeneficiaryUpdateRequest(
            nickname="Updated Recipient"
        ),
        request_id=request_id
    )

    service.delete_beneficiary(
        user_id,
        result.id,
        request_id=request_id
    )

    service.create_beneficiary(
        user_id,
        create_request,
        request_id=request_id
    )

    with db_session.begin():

        records = db_session.scalars(
            select(AuditLog).where(
                AuditLog.entity_id == result.id,
                AuditLog.entity_type == "BENEFICIARY"
            )
        ).all()

        assert len(records) == 4

        assert {record.action for record in records} == {
            "BENEFICIARY_CREATED",
            "BENEFICIARY_UPDATED",
            "BENEFICIARY_DEACTIVATED",
            "BENEFICIARY_REACTIVATED"
        }

        for record in records:

            assert record.user_id == user_id
            assert record.request_id == request_id
            assert record.transaction_id is None

            assert record.event_details == {
                "category": "BENEFICIARY_MANAGEMENT"
            }


def test_audit_failure_rolls_back_creation(
    service,
    banking_data,
    create_request,
    db_session,
    monkeypatch
):

    def fail_audit(*args, **kwargs):
        raise RuntimeError("Simulated audit failure.")

    monkeypatch.setattr(
        service,
        "_record_audit",
        fail_audit
    )

    with pytest.raises(RuntimeError):

        service.create_beneficiary(
            banking_data["customer_a"],
            create_request
        )

    assert db_session.in_transaction() is False

    result = service.list_beneficiaries(
        banking_data["customer_a"]
    )

    assert result.total == 0


# --------------------------------------------------
# Balance preservation
# --------------------------------------------------

def test_beneficiary_operations_preserve_balance(
    service,
    beneficiary,
    banking_data,
    create_request,
    db_session
):

    user_id = banking_data["customer_a"]

    service.update_beneficiary(
        user_id,
        beneficiary.id,
        BeneficiaryUpdateRequest(
            nickname="Updated Recipient"
        )
    )

    service.delete_beneficiary(
        user_id,
        beneficiary.id
    )

    service.create_beneficiary(
        user_id,
        create_request
    )

    with db_session.begin():

        account = db_session.get(
            Account,
            banking_data["recipient_id"]
        )

        assert account.balance == Decimal("50000.00")


def test_session_reusable_after_duplicate(
    service,
    beneficiary,
    banking_data,
    create_request,
    db_session
):

    with pytest.raises(ConflictException):

        service.create_beneficiary(
            banking_data["customer_a"],
            create_request
        )

    assert db_session.in_transaction() is False

    result = service.get_beneficiary(
        banking_data["customer_a"],
        beneficiary.id
    )

    assert result.id == beneficiary.id