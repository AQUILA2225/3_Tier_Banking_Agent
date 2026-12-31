import pytest
from pydantic import ValidationError

from app.schemas.agent_output import (
    AgentMessageCode,
    AgentOutput,
    AgentResponseType,
)


pytestmark = pytest.mark.unit


VALID_COMBINATIONS = [
    ("GENERAL_RESPONSE", "GREETING"),
    ("GENERAL_RESPONSE", "ASK_FOR_DETAILS"),
    ("GENERAL_RESPONSE", "BANKING_HELP"),
    (
        "ACCOUNT_INFORMATION",
        "ACCOUNT_DETAILS_AVAILABLE",
    ),
    (
        "TRANSACTION_INFORMATION",
        "TRANSACTION_DETAILS_AVAILABLE",
    ),
    (
        "CONFIRMATION_REQUIRED",
        "CONFIRM_TRANSFER",
    ),
    (
        "HUMAN_REVIEW_REQUIRED",
        "WAIT_FOR_REVIEW",
    ),
    (
        "REQUEST_REJECTED",
        "UNSUPPORTED_REQUEST",
    ),
    (
        "REQUEST_REJECTED",
        "REQUEST_BLOCKED",
    ),
]


@pytest.mark.parametrize(
    "response_type,message_code",
    VALID_COMBINATIONS,
)
def test_valid_output(response_type, message_code):

    result = AgentOutput(
        response_type=response_type,
        message_code=message_code,
    )

    assert result.response_type.value == response_type
    assert result.message_code.value == message_code


INVALID_COMBINATIONS = [
    (response_type.value, message_code.value)
    for response_type in AgentResponseType
    for message_code in AgentMessageCode
    if (
        response_type.value,
        message_code.value,
    ) not in VALID_COMBINATIONS
]


@pytest.mark.parametrize(
    "response_type,message_code",
    INVALID_COMBINATIONS,
)
def test_inconsistent_output_rejected(
    response_type,
    message_code,
):

    with pytest.raises(ValidationError):

        AgentOutput(
            response_type=response_type,
            message_code=message_code,
        )


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"response_type": "GENERAL_RESPONSE"},
        {"message_code": "GREETING"},
        {
            "response_type": "INVALID",
            "message_code": "GREETING",
        },
        {
            "response_type": "GENERAL_RESPONSE",
            "message_code": "INVALID",
        },
        {
            "response_type": None,
            "message_code": "GREETING",
        },
        {
            "response_type": True,
            "message_code": "GREETING",
        },
        {
            "response_type": 123,
            "message_code": "GREETING",
        },
        {
            "response_type": "GENERAL_RESPONSE",
            "message_code": [],
        },
        {
            "response_type": "GENERAL_RESPONSE",
            "message_code": {},
        },
    ],
)
def test_invalid_output_rejected(payload):

    with pytest.raises(ValidationError):
        AgentOutput.model_validate(payload)


@pytest.mark.parametrize(
    "field,value",
    [
        ("message", "Transfer successful"),
        ("balance", 50000),
        ("amount", 10000),
        ("transaction_status", "COMPLETED"),
        ("approved", True),
        ("account_number", "1234567890"),
        ("password", "SyntheticPassword"),
    ],
)
def test_unexpected_fields_rejected(field, value):

    payload = {
        "response_type": "GENERAL_RESPONSE",
        "message_code": "GREETING",
        field: value,
    }

    with pytest.raises(ValidationError):
        AgentOutput.model_validate(payload)


def test_output_is_immutable():

    result = AgentOutput(
        response_type="GENERAL_RESPONSE",
        message_code="GREETING",
    )

    with pytest.raises(ValidationError):

        result.message_code = (
            AgentMessageCode.BANKING_HELP
        )


def test_json_serialization():

    result = AgentOutput(
        response_type="GENERAL_RESPONSE",
        message_code="GREETING",
    )

    assert result.model_dump(mode="json") == {
        "response_type": "GENERAL_RESPONSE",
        "message_code": "GREETING",
        "tool_call": None,
    }

def test_json_round_trip():

    result = AgentOutput(
        response_type="GENERAL_RESPONSE",
        message_code="GREETING",
    )

    restored = AgentOutput.model_validate_json(
        result.model_dump_json()
    )
    assert restored == result