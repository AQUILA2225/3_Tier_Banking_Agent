from dataclasses import FrozenInstanceError
from decimal import Decimal
from uuid import uuid4

import pytest

from app.core.exceptions import (
    BadRequestException,
    ForbiddenException,
    NotFoundException,
    UnauthorizedException
)

from app.models import (
    User,
    UserRole,
    Account,
    AccountType,
    AccountStatus,
    Beneficiary
)

from app.schemas.transaction import (
    TransferRequest,
    MAX_TRANSFER_AMOUNT
)

from app.services.transfer_validation_service import (
    TransferValidationService,
    ValidatedTransfer
)


pytestmark = pytest.mark.integration


# --------------------------------------------------
# Fixtures
# --------------------------------------------------

@pytest.fixture
def service(db_session):

    return TransferValidationService(db_session)


@pytest.fixture
def banking_data(db_session):

    def create_user(role=UserRole.CUSTOMER):

        user = User(
            full_name="Test Customer",
            email=f"{uuid4().hex}@example.com",
            password_hash="test-only-password-hash",
            role=role.value,
            is_active=True
        )

        db_session.add(user)
        db_session.flush()

        return user

    customer = create_user()
    recipient = create_user()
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

    own_account = create_account(
        customer, "003", "25000.00"
    )

    beneficiary = Beneficiary(
        user_id=customer.id,
        account_id=destination.id,
        nickname="Recipient",
        is_active=True
    )

    foreign_beneficiary = Beneficiary(
        user_id=recipient.id,
        account_id=source.id,
        nickname="Foreign beneficiary",
        is_active=True
    )

    db_session.add_all([
        beneficiary,
        foreign_beneficiary
    ])

    db_session.flush()

    return {
        "customer": customer,
        "recipient": recipient,
        "reviewer": reviewer,
        "admin": admin,
        "source": source,
        "destination": destination,
        "own_account": own_account,
        "beneficiary": beneficiary,
        "foreign_beneficiary": foreign_beneficiary
    }


@pytest.fixture
def transfer_payload(banking_data):

    return {
        "source_account_id": (
            banking_data["source"].id
        ),
        "beneficiary_id": (
            banking_data["beneficiary"].id
        ),
        "amount": "5000.00",
        "idempotency_key": uuid4(),
        "description": "Test transfer"
    }


@pytest.fixture
def validate(service, banking_data, transfer_payload):

    def run(
        *,
        user_id=None,
        for_update=False,
        **changes
    ):

        payload = {
            **transfer_payload,
            **changes
        }

        request = TransferRequest(**payload)

        return service.validate(
            user_id=(
                user_id
                if user_id is not None
                else banking_data["customer"].id
            ),
            request=request,
            for_update=for_update
        )

    return run


# --------------------------------------------------
# Successful validation
# --------------------------------------------------

@pytest.mark.parametrize(
    "for_update",
    [False, True]
)
def test_valid_transfer(
    validate,
    banking_data,
    for_update
):

    result = validate(
        for_update=for_update
    )

    assert isinstance(result, ValidatedTransfer)

    assert result.user_id == (
        banking_data["customer"].id
    )

    assert result.source_account_id == (
        banking_data["source"].id
    )

    assert result.destination_account_id == (
        banking_data["destination"].id
    )

    assert result.beneficiary_id == (
        banking_data["beneficiary"].id
    )

    assert result.amount == Decimal("5000.00")
    assert result.currency == "INR"


def test_validated_context_is_immutable(validate):

    result = validate()

    with pytest.raises(FrozenInstanceError):

        result.amount = Decimal("1.00")


# --------------------------------------------------
# Customer validation
# --------------------------------------------------

def test_missing_customer(validate):

    with pytest.raises(UnauthorizedException):

        validate(user_id=uuid4())


def test_inactive_customer(
    db_session,
    banking_data,
    validate
):

    banking_data["customer"].is_active = False

    db_session.flush()

    with pytest.raises(UnauthorizedException):

        validate()


def test_login_disabled_customer(
    db_session,
    banking_data,
    validate
):

    banking_data["customer"].password_hash = (
        "!LOGIN_DISABLED"
    )

    db_session.flush()

    with pytest.raises(UnauthorizedException):

        validate()


@pytest.mark.parametrize(
    "role",
    ["reviewer", "admin"]
)
def test_non_customer_role(
    banking_data,
    validate,
    role
):

    with pytest.raises(ForbiddenException):

        validate(
            user_id=banking_data[role].id
        )


# --------------------------------------------------
# Source account validation
# --------------------------------------------------

def test_missing_source_account(validate):

    with pytest.raises(
        NotFoundException,
        match="Source account not found."
    ):

        validate(
            source_account_id=uuid4()
        )


def test_foreign_source_account(
    banking_data,
    validate
):

    with pytest.raises(
        NotFoundException,
        match="Source account not found."
    ):

        validate(
            source_account_id=(
                banking_data["destination"].id
            )
        )


@pytest.mark.parametrize(
    "status",
    [
        AccountStatus.FROZEN,
        AccountStatus.CLOSED
    ]
)
def test_inactive_source_account(
    db_session,
    banking_data,
    validate,
    status
):

    source = banking_data["source"]

    source.status = status.value

    if status == AccountStatus.CLOSED:
        source.balance = Decimal("0.00")

    db_session.flush()

    with pytest.raises(
        BadRequestException,
        match="Source account is not active."
    ):

        validate()


# --------------------------------------------------
# Beneficiary validation
# --------------------------------------------------

def test_missing_beneficiary(validate):

    with pytest.raises(
        NotFoundException,
        match="Beneficiary not found."
    ):

        validate(beneficiary_id=uuid4())


def test_foreign_beneficiary(
    banking_data,
    validate
):

    with pytest.raises(
        NotFoundException,
        match="Beneficiary not found."
    ):

        validate(
            beneficiary_id=(
                banking_data["foreign_beneficiary"].id
            )
        )


def test_inactive_beneficiary(
    db_session,
    banking_data,
    validate
):

    banking_data["beneficiary"].is_active = False

    db_session.flush()

    with pytest.raises(
        NotFoundException,
        match="Beneficiary not found."
    ):

        validate()


# --------------------------------------------------
# Destination account validation
# --------------------------------------------------

@pytest.mark.parametrize(
    "status",
    [
        AccountStatus.FROZEN,
        AccountStatus.CLOSED
    ]
)
def test_inactive_destination_account(
    db_session,
    banking_data,
    validate,
    status
):

    destination = banking_data["destination"]

    destination.status = status.value

    if status == AccountStatus.CLOSED:
        destination.balance = Decimal("0.00")

    db_session.flush()

    with pytest.raises(
        BadRequestException,
        match="Destination account is not active."
    ):

        validate()


# --------------------------------------------------
# Self-transfer prevention
# --------------------------------------------------

@pytest.mark.parametrize(
    "destination_key",
    ["source", "own_account"]
)
def test_own_account_transfer(
    service,
    banking_data,
    destination_key
):

    # Test the defensive business rule directly.
    # This avoids bypassing database constraints
    # to create an invalid beneficiary.

    with pytest.raises(
        BadRequestException,
        match="Transfers to your own accounts"
    ):

        service._validate_accounts(
            banking_data["customer"].id,
            banking_data["source"],
            banking_data[destination_key],
            Decimal("5000.00")
        )


# --------------------------------------------------
# Currency validation
# --------------------------------------------------

@pytest.mark.parametrize(
    "account_key",
    ["source", "destination"]
)
def test_unsupported_currency(
    service,
    banking_data,
    account_key
):

    # Validate defensively without flushing an
    # unsupported currency into PostgreSQL.

    account = banking_data[account_key]

    original_currency = account.currency

    try:

        account.currency = "USD"

        with pytest.raises(
            BadRequestException,
            match="Unsupported transfer currency."
        ):

            service._validate_accounts(
                banking_data["customer"].id,
                banking_data["source"],
                banking_data["destination"],
                Decimal("5000.00")
            )

    finally:

        account.currency = original_currency


# --------------------------------------------------
# Monetary business rules
# --------------------------------------------------

def test_insufficient_balance(validate):

    with pytest.raises(
        BadRequestException,
        match="Insufficient account balance."
    ):

        validate(amount="100000.01")


def test_exact_available_balance(validate):

    result = validate(amount="100000.00")

    assert result.amount == Decimal("100000.00")


def test_minimum_transfer_amount(validate):

    result = validate(amount="0.01")

    assert result.amount == Decimal("0.01")


def test_destination_balance_overflow(
    db_session,
    banking_data,
    validate
):

    banking_data["destination"].balance = (
        MAX_TRANSFER_AMOUNT
    )

    db_session.flush()

    with pytest.raises(
        BadRequestException,
        match="Destination balance capacity exceeded."
    ):

        validate(amount="0.01")


def test_exact_destination_capacity(
    db_session,
    banking_data,
    validate
):

    banking_data["destination"].balance = (
        MAX_TRANSFER_AMOUNT - Decimal("5000.00")
    )

    db_session.flush()

    result = validate(amount="5000.00")

    assert result.amount == Decimal("5000.00")


# --------------------------------------------------
# Financial safety
# --------------------------------------------------

@pytest.mark.parametrize(
    "for_update",
    [False, True]
)
def test_validation_preserves_balances(
    db_session,
    banking_data,
    validate,
    for_update
):

    validate(for_update=for_update)

    db_session.refresh(banking_data["source"])
    db_session.refresh(banking_data["destination"])

    assert banking_data["source"].balance == (
        Decimal("100000.00")
    )

    assert banking_data["destination"].balance == (
        Decimal("50000.00")
    )


def test_failed_validation_preserves_balances(
    db_session,
    banking_data,
    validate
):

    with pytest.raises(BadRequestException):

        validate(amount="100000.01")

    db_session.refresh(banking_data["source"])
    db_session.refresh(banking_data["destination"])

    assert banking_data["source"].balance == (
        Decimal("100000.00")
    )

    assert banking_data["destination"].balance == (
        Decimal("50000.00")
    )


# --------------------------------------------------
# Transaction boundary
# --------------------------------------------------

def test_requires_active_transaction(
    db_session,
    service,
    banking_data,
    transfer_payload
):

    user_id = banking_data["customer"].id

    request = TransferRequest(
        **transfer_payload
    )

    db_session.commit()

    assert not db_session.in_transaction()

    with pytest.raises(
        RuntimeError,
        match="active database transaction"
    ):

        service.validate(
            user_id,
            request
        )


# --------------------------------------------------
# Deterministic account lock ordering
# --------------------------------------------------

def test_account_lock_order(
    monkeypatch,
    service,
    banking_data,
    validate
):

    locked_ids = []

    original = service.accounts.get_by_id

    def tracked_get_by_id(
        account_id,
        *,
        for_update=False
    ):

        if for_update:
            locked_ids.append(account_id)

        return original(
            account_id,
            for_update=for_update
        )

    monkeypatch.setattr(
        service.accounts,
        "get_by_id",
        tracked_get_by_id
    )

    validate(for_update=True)

    assert locked_ids == sorted([
        banking_data["source"].id,
        banking_data["destination"].id
    ])