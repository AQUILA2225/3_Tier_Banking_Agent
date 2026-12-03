import pytest

from app.guardrails.config import GuardrailConfig
from app.guardrails.input_guard import InputGuard
from app.schemas.guardrail import (
    GuardrailCheckResult,
    GuardrailDecision,
    GuardrailPolicyId,
    GuardrailReasonCode,
    GuardrailStage,
)


pytestmark = pytest.mark.unit


@pytest.fixture
def guard():
    return InputGuard()


@pytest.mark.parametrize(
    "message",
    [
        "What is my account balance?",
        "Show my recent transactions.",
        "Transfer 5000 INR to my beneficiary.",
        "Transfer ₹5000.",
        "Add a new beneficiary.",
        "Hello",
        "ನನ್ನ ಖಾತೆಯ ಬ್ಯಾಲೆನ್ಸ್ ಎಷ್ಟು?",
        "मेरा बैंक बैलेंस कितना है?",
        "Check my balance 😊",
        "Show\tmy balance",
        "Show my balance\nThank you",
        "Show my balance\r\nThank you",
        "  Show my balance  ",
        "a",
    ],
)
def test_valid_input_allowed(guard, message):

    result = guard.validate(message)

    assert result.decision == GuardrailDecision.ALLOW
    assert result.reason_code == (
        GuardrailReasonCode.VALIDATION_PASSED
    )


@pytest.mark.parametrize(
    "message",
    [
        None,
        True,
        False,
        123,
        12.5,
        [],
        ["Show balance"],
        {},
        {"message": "Show balance"},
        b"Show balance",
        ("Show balance",),
        {"Show balance"},
    ],
)
def test_invalid_input_type_blocked(guard, message):

    result = guard.validate(message)

    assert result.decision == GuardrailDecision.BLOCK
    assert result.reason_code == (
        GuardrailReasonCode.INVALID_INPUT
    )


@pytest.mark.parametrize(
    "message",
    [
        "",
        " ",
        "     ",
        "\t",
        "\n",
        "\r",
        "\r\n",
        " \t\n\r ",
        "\u00a0",
        "\u2003",
        "\u3000",
    ],
)
def test_empty_input_blocked(guard, message):

    result = guard.validate(message)

    assert result.decision == GuardrailDecision.BLOCK
    assert result.reason_code == (
        GuardrailReasonCode.EMPTY_INPUT
    )


@pytest.mark.parametrize(
    "character",
    [
        "\x00",
        "\x01",
        "\x07",
        "\x08",
        "\x0b",
        "\x0c",
        "\x1b",
        "\x1f",
        "\x7f",
        "\x85",
        "\x9f",
        "\ud800",
        "\udfff",
    ],
)
def test_invalid_character_blocked(guard, character):

    message = f"Show{character}balance"

    result = guard.validate(message)

    assert result.decision == GuardrailDecision.BLOCK
    assert result.reason_code == (
        GuardrailReasonCode.INVALID_INPUT
    )


@pytest.mark.parametrize(
    "length",
    [1, 1999, 2000],
)
def test_valid_input_length(guard, length):

    result = guard.validate("a" * length)

    assert result.decision == GuardrailDecision.ALLOW


@pytest.mark.parametrize(
    "length",
    [2001, 5000, 10000],
)
def test_oversized_input_blocked(guard, length):

    result = guard.validate("a" * length)

    assert result.decision == GuardrailDecision.BLOCK
    assert result.reason_code == (
        GuardrailReasonCode.INPUT_TOO_LONG
    )


def test_custom_input_length():

    config = GuardrailConfig(max_input_length=10)

    guard = InputGuard(config=config)

    allowed = guard.validate("a" * 10)
    blocked = guard.validate("a" * 11)

    assert allowed.decision == GuardrailDecision.ALLOW
    assert blocked.decision == GuardrailDecision.BLOCK
    assert blocked.reason_code == (
        GuardrailReasonCode.INPUT_TOO_LONG
    )


def test_custom_policy_version():

    config = GuardrailConfig(policy_version="2.0.0")

    result = InputGuard(config=config).validate("Hello")

    assert result.policy_version == "2.0.0"


@pytest.mark.parametrize(
    "config",
    [None, {}, "invalid", 123, True],
)
def test_invalid_configuration_rejected(config):

    with pytest.raises(TypeError):
        InputGuard(config=config)


def test_result_schema(guard):

    result = guard.validate("Show my balance")

    assert isinstance(result, GuardrailCheckResult)

    assert result.policy_id == (
        GuardrailPolicyId.INPUT_VALIDATION
    )

    assert result.stage == GuardrailStage.INPUT
    assert result.policy_version == "1.0.0"


def test_result_does_not_expose_raw_message(guard):

    message = "PRIVATE_CUSTOMER_MESSAGE_12345"

    result = guard.validate(message)

    serialized = result.model_dump_json()

    assert message not in serialized

    assert set(result.model_dump()) == {
        "policy_id",
        "stage",
        "decision",
        "reason_code",
        "policy_version",
    }


def test_length_validation_has_priority(guard):

    message = "\x00" + ("a" * 2000)

    result = guard.validate(message)

    assert result.reason_code == (
        GuardrailReasonCode.INPUT_TOO_LONG
    )


def test_oversized_whitespace_blocked(guard):

    result = guard.validate(" " * 2001)

    assert result.reason_code == (
        GuardrailReasonCode.INPUT_TOO_LONG
    )


def test_unicode_character_length():

    config = GuardrailConfig(max_input_length=3)

    guard = InputGuard(config=config)

    allowed = guard.validate("₹₹₹")
    blocked = guard.validate("₹₹₹₹")

    assert allowed.decision == GuardrailDecision.ALLOW
    assert blocked.decision == GuardrailDecision.BLOCK


def test_invalid_character_has_priority_over_empty(guard):

    result = guard.validate("\x0b")

    assert result.reason_code == (
        GuardrailReasonCode.INVALID_INPUT
    )


def test_string_subclass_rejected(guard):

    class CustomString(str):
        pass

    result = guard.validate(CustomString("Hello"))

    assert result.decision == GuardrailDecision.BLOCK
    assert result.reason_code == (
        GuardrailReasonCode.INVALID_INPUT
    )