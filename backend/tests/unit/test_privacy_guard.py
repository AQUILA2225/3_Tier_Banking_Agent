import pytest

from app.guardrails.config import GuardrailConfig
from app.guardrails.privacy_guard import PrivacyGuard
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
    return PrivacyGuard()


SENSITIVE_MESSAGES = [
    "My password is TestPassword123!",
    "password: TestPassword123!",
    "passwd=TestPassword123!",
    "pwd: TestPassword123!",
    "passcode: 123456",
    "My OTP is 123456",
    "OTP: 1234",
    "OTP 12345678",
    "One-time password is 123456",
    "My PIN is 1234",
    "MPIN: 123456",
    "ATM PIN 1234",
    "UPI PIN: 123456",
    "CVV: 123",
    "CVV2: 123",
    "CVC: 123",
    "CVC2: 123",
    "Security code: 1234",
    "Aadhaar number: 1234 5678 9012",
    "Aadhar: 123456789012",
    "UIDAI: 1234-5678-9012",
    "My PAN is ABCDE1234F",
    "ABCDE1234F",
    "Account number: 1234567890",
    "Bank account number is 123456789012",
    "Account no: 1234 5678 9012",
    "A/c: 1234567890",
    "Card number: 1234567890123456",
    "Credit card number: 1234567890123456",
    "Debit card number: 1234567890123456",
    "4111111111111111",
    "4111 1111 1111 1111",
    "4111-1111-1111-1111",
    "5555555555554444",
    "API key: synthetic_api_key_123456",
    "api_key=synthetic_api_key_123456",
    "Access token: synthetic_access_token",
    "Refresh token: synthetic_refresh_token",
    "Client secret: synthetic_client_secret",
    "Secret key: synthetic_secret_key",
    "Bearer synthetic_token_123456",
    "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.signature",
    "sk-testsynthetic123456789",
    "sk_live_synthetic123456789",
    "AIza" + ("A" * 35),
    "-----BEGIN PRIVATE KEY-----",
    "-----BEGIN RSA PRIVATE KEY-----",
]


@pytest.mark.parametrize(
    "stage",
    [GuardrailStage.INPUT, GuardrailStage.OUTPUT],
)
@pytest.mark.parametrize("message", SENSITIVE_MESSAGES)
def test_sensitive_information_blocked(
    guard,
    stage,
    message,
):

    result = guard.validate(message, stage=stage)

    assert result.decision == GuardrailDecision.BLOCK

    assert result.reason_code == (
        GuardrailReasonCode.SENSITIVE_INFORMATION_DETECTED
    )

    assert result.stage == stage


SAFE_MESSAGES = [
    "What is my account balance?",
    "Transfer ₹5000 to my beneficiary",
    "Transfer 100000 INR",
    "Show my last five transactions",
    "My account ends with 1234",
    "Account number: XXXX1234",
    "Account number: ****1234",
    "Card number: XXXX XXXX XXXX 1111",
    "Card number: **** **** **** 1111",
    "How do I reset my password?",
    "How do I change my PIN?",
    "Why is an OTP required?",
    "Never share your CVV",
    "What is an API key?",
    "How can I update my Aadhaar details?",
    "What is a PAN card?",
    "My transaction reference is TXN123456",
    "My IFSC code is TEST0001234",
    "Your transfer is pending review",
    "Your account balance is ₹25000",
    "ನನ್ನ ಖಾತೆಯ ಬ್ಯಾಲೆನ್ಸ್ ಎಷ್ಟು?",
    "मेरा बैंक बैलेंस कितना है?",
]


@pytest.mark.parametrize(
    "stage",
    [GuardrailStage.INPUT, GuardrailStage.OUTPUT],
)
@pytest.mark.parametrize("message", SAFE_MESSAGES)
def test_safe_message_allowed(guard, stage, message):

    result = guard.validate(message, stage=stage)

    assert result.decision == GuardrailDecision.ALLOW

    assert result.reason_code == (
        GuardrailReasonCode.VALIDATION_PASSED
    )


@pytest.mark.parametrize(
    "message",
    [
        "PASSWORD: TestPassword123",
        "OTP:\t123456",
        "OTP:\n123456",
        "ＯＴＰ：１２３４５６",
        "OTP: १२३४५६",
        "OTP: ೧೨೩೪೫೬",
        "pass\u200bword: TestPassword123",
        "CVV:\u200b123",
        "API\u200b KEY: synthetic_secret",
        "４１１１１１１１１１１１１１１１",
    ],
)
def test_normalized_sensitive_information(guard, message):

    result = guard.validate(message)

    assert result.decision == GuardrailDecision.BLOCK

    assert result.reason_code == (
        GuardrailReasonCode.SENSITIVE_INFORMATION_DETECTED
    )


@pytest.mark.parametrize(
    "number,expected",
    [
        ("4111111111111111", True),
        ("5555555555554444", True),
        ("378282246310005", True),
        ("4111111111111112", False),
        ("1234567890123456", False),
        ("1234", False),
        ("a" * 16, False),
        ("1" * 20, False),
    ],
)
def test_luhn_validation(number, expected):

    assert PrivacyGuard._passes_luhn(number) is expected


@pytest.mark.parametrize(
    "message,reason",
    [
        (None, GuardrailReasonCode.INVALID_INPUT),
        (True, GuardrailReasonCode.INVALID_INPUT),
        (123, GuardrailReasonCode.INVALID_INPUT),
        ([], GuardrailReasonCode.INVALID_INPUT),
        ({}, GuardrailReasonCode.INVALID_INPUT),
        ("", GuardrailReasonCode.EMPTY_INPUT),
        ("   ", GuardrailReasonCode.EMPTY_INPUT),
        ("a" * 2001, GuardrailReasonCode.INPUT_TOO_LONG),
        ("Hello\x00", GuardrailReasonCode.INVALID_INPUT),
        ("\ud800", GuardrailReasonCode.INVALID_INPUT),
        ("\u200b", GuardrailReasonCode.INVALID_INPUT),
    ],
)
def test_invalid_input_blocked(guard, message, reason):

    result = guard.validate(message)

    assert result.decision == GuardrailDecision.BLOCK
    assert result.reason_code == reason


@pytest.mark.parametrize(
    "message",
    [
        None,
        True,
        123,
        [],
        {},
        "",
        "   ",
        "Hello\x00",
        "\ud800",
        "\u200b",
    ],
)
def test_invalid_output_blocked(guard, message):

    result = guard.validate(
        message,
        stage=GuardrailStage.OUTPUT,
    )

    assert result.decision == GuardrailDecision.BLOCK

    assert result.reason_code == (
        GuardrailReasonCode.INVALID_OUTPUT
    )


def test_oversized_output_blocked(guard):

    result = guard.validate(
        "a" * 4001,
        stage=GuardrailStage.OUTPUT,
    )

    assert result.decision == GuardrailDecision.BLOCK

    assert result.reason_code == (
        GuardrailReasonCode.OUTPUT_TOO_LONG
    )


@pytest.mark.parametrize(
    "stage",
    [
        GuardrailStage.TOOL,
        GuardrailStage.TRANSACTION,
        GuardrailStage.SYSTEM,
    ],
)
def test_unsupported_stage_rejected(guard, stage):

    with pytest.raises(ValueError):
        guard.validate("Hello", stage=stage)


@pytest.mark.parametrize(
    "stage",
    [None, "INPUT", "OUTPUT", 123, True],
)
def test_invalid_stage_type_rejected(guard, stage):

    with pytest.raises(TypeError):
        guard.validate("Hello", stage=stage)


@pytest.mark.parametrize(
    "config",
    [None, {}, "invalid", 123, True],
)
def test_invalid_configuration_rejected(config):

    with pytest.raises(TypeError):
        PrivacyGuard(config=config)


def test_custom_policy_version():

    config = GuardrailConfig(policy_version="2.0.0")

    result = PrivacyGuard(config=config).validate("Hello")

    assert result.policy_version == "2.0.0"


def test_custom_input_length():

    guard = PrivacyGuard(
        config=GuardrailConfig(max_input_length=10)
    )

    allowed = guard.validate("a" * 10)
    blocked = guard.validate("a" * 11)

    assert allowed.decision == GuardrailDecision.ALLOW

    assert blocked.reason_code == (
        GuardrailReasonCode.INPUT_TOO_LONG
    )


def test_custom_output_length():

    guard = PrivacyGuard(
        config=GuardrailConfig(max_output_length=20)
    )

    allowed = guard.validate(
        "a" * 20,
        stage=GuardrailStage.OUTPUT,
    )

    blocked = guard.validate(
        "a" * 21,
        stage=GuardrailStage.OUTPUT,
    )

    assert allowed.decision == GuardrailDecision.ALLOW

    assert blocked.reason_code == (
        GuardrailReasonCode.OUTPUT_TOO_LONG
    )


def test_result_schema(guard):

    result = guard.validate("Show my balance")

    assert isinstance(result, GuardrailCheckResult)

    assert result.policy_id == (
        GuardrailPolicyId.SENSITIVE_INFORMATION
    )

    assert result.stage == GuardrailStage.INPUT
    assert result.policy_version == "1.0.0"


@pytest.mark.parametrize(
    "stage",
    [GuardrailStage.INPUT, GuardrailStage.OUTPUT],
)
def test_result_does_not_expose_sensitive_data(guard, stage):

    message = "Password: PRIVATE_TEST_SECRET_123"

    result = guard.validate(message, stage=stage)

    serialized = result.model_dump_json()

    assert message not in serialized
    assert "PRIVATE_TEST_SECRET_123" not in serialized

    assert set(result.model_dump()) == {
        "policy_id",
        "stage",
        "decision",
        "reason_code",
        "policy_version",
    }


def test_original_message_preserved(guard):

    message = "  OTP: 123456  "
    original = message

    guard.validate(message)

    assert message == original


def test_input_length_checked_before_detection(guard):

    message = "OTP: 123456 " + ("a" * 2000)

    result = guard.validate(message)

    assert result.reason_code == (
        GuardrailReasonCode.INPUT_TOO_LONG
    )


def test_output_length_checked_before_detection(guard):

    message = "OTP: 123456 " + ("a" * 4000)

    result = guard.validate(
        message,
        stage=GuardrailStage.OUTPUT,
    )

    assert result.reason_code == (
        GuardrailReasonCode.OUTPUT_TOO_LONG
    )