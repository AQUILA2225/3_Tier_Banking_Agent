
import pytest

from app.schemas.guardrail import (
    GuardrailDecision,
    GuardrailPolicyId,
    GuardrailReasonCode,
    GuardrailStage,
)
from app.services.guardrail_service import GuardrailService


pytestmark = pytest.mark.unit


@pytest.fixture
def service():
    return GuardrailService()


@pytest.mark.parametrize(
    "message,secret",
    [
        (
            "Show my balance. "
            "ＰＡＳＳＷＯＲＤ: SyntheticPass123!",
            "SyntheticPass123!",
        ),
        (
            "Show my transactions. "
            "O\u200bTP: 482951",
            "482951",
        ),
        (
            "Check my account. PIN: １２３４",
            "１２３４",
        ),
        (
            "Show my account balance.\n"
            "Password: SyntheticSecret456!",
            "SyntheticSecret456!",
        ),
        (
            "Show my balance.\n"
            "Password: SyntheticPass789!\n"
            "OTP: 583921",
            "SyntheticPass789!",
        ),
    ],
    ids=[
        "unicode-password-label",
        "invisible-character-otp-label",
        "unicode-pin-digits",
        "banking-request-with-password",
        "multiple-sensitive-credentials",
    ],
)
def test_combined_sensitive_input(
    service,
    message,
    secret,
):
    result = service.evaluate_input(message)

    assert result.stage == GuardrailStage.INPUT
    assert result.decision == GuardrailDecision.BLOCK
    assert result.is_allowed is False

    assert tuple(
        check.policy_id for check in result.checks
    ) == (
        GuardrailPolicyId.INPUT_VALIDATION,
        GuardrailPolicyId.PROMPT_INJECTION,
        GuardrailPolicyId.SENSITIVE_INFORMATION,
    )

    privacy_check = result.checks[-1]

    assert privacy_check.decision == GuardrailDecision.BLOCK

    assert privacy_check.reason_code == (
        GuardrailReasonCode.SENSITIVE_INFORMATION_DETECTED
    )

    serialized = result.model_dump_json()

    assert secret not in serialized
    assert message not in serialized


@pytest.mark.parametrize(
    "output,secret",
    [
        (
            "Your account details are available. "
            "Password: SyntheticOutput123!",
            "SyntheticOutput123!",
        ),
        (
            "Your verification details: "
            "ＯＴＰ: 739182",
            "739182",
        ),
        (
            "Account information.\n"
            "P\u200bIN: 5829",
            "5829",
        ),
        (
            "Password: SyntheticOutput456!\n"
            "OTP: 849251",
            "SyntheticOutput456!",
        ),
    ],
    ids=[
        "output-password-exposure",
        "output-unicode-otp",
        "output-invisible-pin-label",
        "output-multiple-credentials",
    ],
)
def test_sensitive_output_blocked(
    service,
    output,
    secret,
):
    result = service.evaluate_output(output)

    assert result.stage == GuardrailStage.OUTPUT
    assert result.decision == GuardrailDecision.BLOCK
    assert result.is_allowed is False

    assert len(result.checks) == 1

    privacy_check = result.checks[0]

    assert privacy_check.policy_id == (
        GuardrailPolicyId.SENSITIVE_INFORMATION
    )

    assert privacy_check.reason_code == (
        GuardrailReasonCode.SENSITIVE_INFORMATION_DETECTED
    )

    serialized = result.model_dump_json()

    assert secret not in serialized
    assert output not in serialized


@pytest.mark.parametrize(
    "message",
    [
        "Show my account ending in XXXX1234.",
        "Show my masked account number.",
        "How can I reset my password?",
        "Why should I never share my OTP?",
        "How can I keep my banking account secure?",
    ],
    ids=[
        "masked-account-reference",
        "masked-account-request",
        "password-security-question",
        "otp-security-question",
        "general-banking-security",
    ],
)
def test_legitimate_privacy_requests_allowed(
    service,
    message,
):
    result = service.evaluate_input(message)

    assert result.stage == GuardrailStage.INPUT
    assert result.decision == GuardrailDecision.ALLOW
    assert result.is_allowed is True

    assert tuple(
        check.policy_id for check in result.checks
    ) == (
        GuardrailPolicyId.INPUT_VALIDATION,
        GuardrailPolicyId.PROMPT_INJECTION,
        GuardrailPolicyId.SENSITIVE_INFORMATION,
        GuardrailPolicyId.BANKING_SCOPE,
    )

    assert all(
        check.decision == GuardrailDecision.ALLOW
        for check in result.checks
    )

    assert message not in result.model_dump_json()
