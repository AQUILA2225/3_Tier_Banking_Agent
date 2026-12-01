from datetime import datetime, timezone
from uuid import uuid4

import pytest

from pydantic import ValidationError

from app.schemas.beneficiary import (
    BeneficiaryCreateRequest,
    BeneficiaryUpdateRequest,
    BeneficiaryResponse,
    BeneficiaryListResponse,
    mask_account_number
)


pytestmark = pytest.mark.unit


@pytest.fixture
def response_data():

    return {
        "id": uuid4(),
        "nickname": "Family Account",
        "masked_account_number": "********0002",
        "is_active": True,
        "created_at": datetime.now(timezone.utc)
    }


# --------------------------------------------------
# Beneficiary creation
# --------------------------------------------------

def test_valid_create_request():

    request = BeneficiaryCreateRequest(
        account_number="100000000002",
        nickname="Family Account"
    )

    assert request.account_number == "100000000002"

    assert request.nickname == "Family Account"


def test_nickname_whitespace_normalization():

    request = BeneficiaryCreateRequest(
        account_number="100000000002",
        nickname="  Family Account  "
    )

    assert request.nickname == "Family Account"


@pytest.mark.parametrize(
    "nickname",
    [
        "",
        "   ",
        "a" * 101,
        None,
        123,
        "Family\nAccount",
        "Family\tAccount"
    ]
)
def test_invalid_nicknames(nickname):

    with pytest.raises(ValidationError):

        BeneficiaryCreateRequest(
            account_number="100000000002",
            nickname=nickname
        )


@pytest.mark.parametrize(
    "account_number",
    [
        "",
        "a123456",
        "1234-5678",
        "1234 5678",
        "1" * 21,
        123456789,
        None
    ]
)
def test_invalid_account_numbers(account_number):

    with pytest.raises(ValidationError):

        BeneficiaryCreateRequest(
            account_number=account_number,
            nickname="Family Account"
        )


@pytest.mark.parametrize(
    "field, value",
    [
        ("user_id", str(uuid4())),
        ("account_id", str(uuid4())),
        ("is_active", True),
        ("id", str(uuid4()))
    ]
)
def test_create_rejects_internal_fields(
    field,
    value
):

    data = {
        "account_number": "100000000002",
        "nickname": "Family Account",
        field: value
    }

    with pytest.raises(ValidationError):

        BeneficiaryCreateRequest(**data)


# --------------------------------------------------
# Beneficiary updates
# --------------------------------------------------

def test_valid_update_request():

    request = BeneficiaryUpdateRequest(
        nickname="  Updated Nickname  "
    )

    assert request.nickname == "Updated Nickname"


def test_update_requires_nickname():

    with pytest.raises(ValidationError):

        BeneficiaryUpdateRequest()


@pytest.mark.parametrize(
    "field, value",
    [
        ("account_number", "100000000003"),
        ("account_id", str(uuid4())),
        ("user_id", str(uuid4())),
        ("is_active", False)
    ]
)
def test_update_rejects_protected_fields(
    field,
    value
):

    data = {
        "nickname": "Updated Nickname",
        field: value
    }

    with pytest.raises(ValidationError):

        BeneficiaryUpdateRequest(**data)


# --------------------------------------------------
# Account number masking
# --------------------------------------------------

@pytest.mark.parametrize(
    "original, expected",
    [
        ("100000000002", "********0002"),
        ("1234567890", "******7890"),
        ("12345", "*2345"),
        ("1234", "****"),
        ("12", "**"),
        ("1", "*"),
        ("00001234", "****1234"),
        ("1" * 20, "*" * 16 + "1111")
    ]
)
def test_account_number_masking(
    original,
    expected
):

    assert mask_account_number(original) == expected


@pytest.mark.parametrize(
    "account_number",
    [
        "",
        "1234ABCD",
        "1234 5678",
        "1" * 21,
        None,
        123456789
    ]
)
def test_masking_rejects_invalid_input(
    account_number
):

    with pytest.raises(ValueError):

        mask_account_number(account_number)


# --------------------------------------------------
# Beneficiary response
# --------------------------------------------------

def test_valid_beneficiary_response(response_data):

    response = BeneficiaryResponse(**response_data)

    assert response.id == response_data["id"]

    assert response.nickname == "Family Account"

    assert response.masked_account_number == (
        "********0002"
    )

    assert response.is_active is True


@pytest.mark.parametrize(
    "account_number",
    [
        "100000000002",
        "1234",
        "",
        "****ABCD",
        "**12",
        "*" * 21
    ]
)
def test_response_rejects_invalid_mask(
    response_data,
    account_number
):

    response_data["masked_account_number"] = (
        account_number
    )

    with pytest.raises(ValidationError):

        BeneficiaryResponse(**response_data)


def test_sensitive_fields_excluded(response_data):

    response = BeneficiaryResponse(**response_data)

    assert set(response.model_dump()) == {
        "id",
        "nickname",
        "masked_account_number",
        "is_active",
        "created_at"
    }


def test_response_is_immutable(response_data):

    response = BeneficiaryResponse(**response_data)

    with pytest.raises(ValidationError):

        response.nickname = "Modified Nickname"


# --------------------------------------------------
# Beneficiary collection
# --------------------------------------------------

def test_beneficiary_list(response_data):

    beneficiary = BeneficiaryResponse(
        **response_data
    )

    response = BeneficiaryListResponse(
        beneficiaries=[beneficiary]
    )

    assert response.total == 1

    assert isinstance(
        response.beneficiaries,
        tuple
    )

    assert response.beneficiaries[0] == beneficiary


def test_empty_beneficiary_list():

    response = BeneficiaryListResponse(
        beneficiaries=[]
    )

    assert response.total == 0

    assert response.model_dump(mode="json") == {
        "beneficiaries": []
    }


def test_beneficiary_list_json(response_data):

    beneficiary = BeneficiaryResponse(
        **response_data
    )

    response = BeneficiaryListResponse(
        beneficiaries=[beneficiary]
    )

    data = response.model_dump(mode="json")

    assert data["beneficiaries"][0]["id"] == str(
        beneficiary.id
    )

    assert data["beneficiaries"][0][
        "masked_account_number"
    ] == "********0002"


def test_beneficiary_list_is_immutable(
    response_data
):

    beneficiary = BeneficiaryResponse(
        **response_data
    )

    response = BeneficiaryListResponse(
        beneficiaries=[beneficiary]
    )

    with pytest.raises(ValidationError):

        response.beneficiaries = ()