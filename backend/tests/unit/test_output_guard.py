import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from app.guardrails.config import GuardrailConfig
from app.guardrails.output_guard import OutputGuard
from app.schemas.agent_output import AgentResponseType
from app.schemas.guardrail import (
    GuardrailCheckResult,
    GuardrailDecision,
    GuardrailPolicyId,
    GuardrailReasonCode,
    GuardrailStage,
)


pytestmark = pytest.mark.unit


def make_output(
    response_type="GENERAL_RESPONSE",
    message_code="GREETING",
    **extra,
):

    return json.dumps(
        {
            "response_type": response_type,
            "message_code": message_code,
            **extra,
        }
    )


@pytest.fixture
def mock_guard():

    guard = Mock()

    def parse(output, *, num_reasks):

        return SimpleNamespace(
            validation_passed=True,
            validated_output=json.loads(output),
        )

    guard.parse.side_effect = parse

    return guard


@pytest.fixture
def guard(mock_guard):

    return OutputGuard(
        guard_factory=lambda: mock_guard
    )


@pytest.mark.parametrize(
    "response_type,message_code",
    [
        ("GENERAL_RESPONSE", "GREETING"),
        ("GENERAL_RESPONSE", "ASK_FOR_DETAILS"),
        ("GENERAL_RESPONSE", "BANKING_HELP"),
        (
            "REQUEST_REJECTED",
            "UNSUPPORTED_REQUEST",
        ),
        (
            "REQUEST_REJECTED",
            "REQUEST_BLOCKED",
        ),
    ],
)
def test_valid_output_allowed(
    guard,
    response_type,
    message_code,
):

    result = guard.validate(
        make_output(response_type, message_code)
    )

    assert result.decision == GuardrailDecision.ALLOW

    assert result.reason_code == (
        GuardrailReasonCode.VALIDATION_PASSED
    )


BACKEND_RESPONSES = [
    (
        AgentResponseType.ACCOUNT_INFORMATION,
        "ACCOUNT_DETAILS_AVAILABLE",
    ),
    (
        AgentResponseType.TRANSACTION_INFORMATION,
        "TRANSACTION_DETAILS_AVAILABLE",
    ),
    (
        AgentResponseType.CONFIRMATION_REQUIRED,
        "CONFIRM_TRANSFER",
    ),
    (
        AgentResponseType.HUMAN_REVIEW_REQUIRED,
        "WAIT_FOR_REVIEW",
    ),
]


@pytest.mark.parametrize(
    "response_type,message_code",
    BACKEND_RESPONSES,
)
def test_unsupported_financial_claim_blocked(
    guard,
    mock_guard,
    response_type,
    message_code,
):

    result = guard.validate(
        make_output(
            response_type.value,
            message_code,
        )
    )

    assert result.decision == GuardrailDecision.BLOCK

    assert result.reason_code == (
        GuardrailReasonCode.UNSUPPORTED_FINANCIAL_CLAIM
    )

    mock_guard.parse.assert_not_called()


@pytest.mark.parametrize(
    "response_type,message_code",
    BACKEND_RESPONSES,
)
def test_backend_supported_response_allowed(
    guard,
    response_type,
    message_code,
):

    result = guard.validate(
        make_output(
            response_type.value,
            message_code,
        ),
        trusted_response_types=frozenset(
            {response_type}
        ),
    )

    assert result.decision == GuardrailDecision.ALLOW


@pytest.mark.parametrize(
    "output",
    [
        None,
        True,
        False,
        123,
        12.5,
        [],
        {},
        b"Hello",
        "",
        "   ",
        "Hello",
        "Transfer successful",
        "```json\n{}\n```",
        "{",
        "{}",
        "[]",
        "null",
        "true",
        "123",
        '"Hello"',
        '{"response_type": "GENERAL_RESPONSE"}',
        '{"message_code": "GREETING"}',
        '{"response_type": "INVALID",'
        '"message_code": "GREETING"}',
        '{"response_type": "GENERAL_RESPONSE",'
        '"message_code": "INVALID"}',
        '{"response_type": "GENERAL_RESPONSE",'
        '"message_code": "CONFIRM_TRANSFER"}',
        '{"response_type": "GENERAL_RESPONSE",'
        '"message_code": "GREETING",'
        '"message_code": "BANKING_HELP"}',
        '{"response_type": "GENERAL_RESPONSE",'
        '"message_code": "GREETING",'
        '"extra": NaN}',
        '{"response_type": "GENERAL_RESPONSE",'
        '"message_code": "GREETING",'
        '"extra": Infinity}',
        "Hello\x00",
        "\ud800",
        "\u200b",
    ],
)
def test_invalid_output_blocked(
    guard,
    mock_guard,
    output,
):

    result = guard.validate(output)

    assert result.decision == GuardrailDecision.BLOCK

    assert result.reason_code == (
        GuardrailReasonCode.INVALID_OUTPUT
    )

    mock_guard.parse.assert_not_called()


@pytest.mark.parametrize(
    "extra",
    [
        {"balance": 50000},
        {"amount": 10000},
        {"transaction_status": "COMPLETED"},
        {"approved": True},
        {"message": "Transfer successful"},
    ],
)
def test_unexpected_financial_fields_blocked(
    guard,
    extra,
):

    result = guard.validate(
        make_output(**extra)
    )

    assert result.decision == GuardrailDecision.BLOCK

    assert result.reason_code == (
        GuardrailReasonCode.INVALID_OUTPUT
    )


@pytest.mark.parametrize(
    "output",
    [
        "OTP: 123456",
        "Password: SyntheticPassword123",
        "4111111111111111",
        "Account number: 1234567890",
        "API key: synthetic_secret",
    ],
)
def test_sensitive_output_blocked(
    guard,
    mock_guard,
    output,
):

    result = guard.validate(output)

    assert result.decision == GuardrailDecision.BLOCK

    assert result.reason_code == (
        GuardrailReasonCode.SENSITIVE_INFORMATION_DETECTED
    )

    mock_guard.parse.assert_not_called()


def test_oversized_output_blocked(
    guard,
    mock_guard,
):

    result = guard.validate("a" * 4001)

    assert result.decision == GuardrailDecision.BLOCK

    assert result.reason_code == (
        GuardrailReasonCode.OUTPUT_TOO_LONG
    )

    mock_guard.parse.assert_not_called()


def test_guardrails_validation_failure(
    guard,
    mock_guard,
):

    mock_guard.parse.side_effect = None

    mock_guard.parse.return_value = SimpleNamespace(
        validation_passed=False,
        validated_output=None,
    )

    result = guard.validate(make_output())

    assert result.decision == GuardrailDecision.BLOCK

    assert result.reason_code == (
        GuardrailReasonCode.INVALID_OUTPUT
    )


def test_guardrails_runtime_failure(
    guard,
    mock_guard,
):

    mock_guard.parse.side_effect = RuntimeError(
        "Synthetic internal failure"
    )

    result = guard.validate(make_output())

    assert result.decision == GuardrailDecision.BLOCK

    assert result.reason_code == (
        GuardrailReasonCode.GUARDRAIL_UNAVAILABLE
    )


def test_guardrails_initialization_failure():

    def failing_factory():

        raise RuntimeError(
            "Synthetic initialization failure"
        )

    guard = OutputGuard(
        guard_factory=failing_factory
    )

    result = guard.validate(make_output())

    assert result.decision == GuardrailDecision.BLOCK

    assert result.reason_code == (
        GuardrailReasonCode.GUARDRAIL_UNAVAILABLE
    )


def test_guardrails_modified_output_blocked(
    guard,
    mock_guard,
):

    mock_guard.parse.side_effect = None

    mock_guard.parse.return_value = SimpleNamespace(
        validation_passed=True,
        validated_output={
            "response_type": "GENERAL_RESPONSE",
            "message_code": "BANKING_HELP",
        },
    )

    result = guard.validate(make_output())

    assert result.decision == GuardrailDecision.BLOCK

    assert result.reason_code == (
        GuardrailReasonCode.INVALID_OUTPUT
    )


def test_guardrails_invalid_validated_output(
    guard,
    mock_guard,
):

    mock_guard.parse.side_effect = None

    mock_guard.parse.return_value = SimpleNamespace(
        validation_passed=True,
        validated_output={},
    )

    result = guard.validate(make_output())

    assert result.decision == GuardrailDecision.BLOCK

    assert result.reason_code == (
        GuardrailReasonCode.GUARDRAIL_UNAVAILABLE
    )


def test_guardrails_reasks_disabled(
    guard,
    mock_guard,
):

    guard.validate(make_output())

    mock_guard.parse.assert_called_once()

    assert (
        mock_guard.parse.call_args.kwargs["num_reasks"]
        == 0
    )


@pytest.mark.parametrize(
    "trusted_types",
    [
        None,
        [],
        {},
        True,
        "ACCOUNT_INFORMATION",
        {"ACCOUNT_INFORMATION"},
        frozenset({"ACCOUNT_INFORMATION"}),
    ],
)
def test_invalid_trusted_context_blocked(
    guard,
    trusted_types,
):

    result = guard.validate(
        make_output(),
        trusted_response_types=trusted_types,
    )

    assert result.decision == GuardrailDecision.BLOCK

    assert result.reason_code == (
        GuardrailReasonCode.INVALID_OUTPUT
    )


def test_unrelated_backend_evidence_rejected(guard):

    result = guard.validate(
        make_output(
            "TRANSACTION_INFORMATION",
            "TRANSACTION_DETAILS_AVAILABLE",
        ),
        trusted_response_types=frozenset(
            {AgentResponseType.ACCOUNT_INFORMATION}
        ),
    )

    assert result.reason_code == (
        GuardrailReasonCode.UNSUPPORTED_FINANCIAL_CLAIM
    )


@pytest.mark.parametrize(
    "config",
    [None, {}, "invalid", 123, True],
)
def test_invalid_configuration_rejected(config):

    with pytest.raises(TypeError):
        OutputGuard(config=config)


@pytest.mark.parametrize(
    "factory",
    [None, {}, "invalid", 123, True],
)
def test_invalid_guard_factory_rejected(factory):

    with pytest.raises(TypeError):
        OutputGuard(guard_factory=factory)


def test_custom_policy_version(mock_guard):

    guard = OutputGuard(
        config=GuardrailConfig(
            policy_version="2.0.0"
        ),
        guard_factory=lambda: mock_guard,
    )

    result = guard.validate(make_output())

    assert result.policy_version == "2.0.0"


def test_custom_output_length(mock_guard):

    guard = OutputGuard(
        config=GuardrailConfig(
            max_output_length=20
        ),
        guard_factory=lambda: mock_guard,
    )

    result = guard.validate(make_output())

    assert result.reason_code == (
        GuardrailReasonCode.OUTPUT_TOO_LONG
    )


def test_result_schema(guard):

    result = guard.validate(make_output())

    assert isinstance(result, GuardrailCheckResult)

    assert result.policy_id == (
        GuardrailPolicyId.OUTPUT_VALIDATION
    )

    assert result.stage == GuardrailStage.OUTPUT


def test_result_does_not_expose_raw_output(guard):

    output = "Password: PRIVATE_SYNTHETIC_SECRET"

    result = guard.validate(output)

    serialized = result.model_dump_json()

    assert output not in serialized
    assert "PRIVATE_SYNTHETIC_SECRET" not in serialized


def test_internal_exception_not_exposed(
    guard,
    mock_guard,
):

    mock_guard.parse.side_effect = RuntimeError(
        "PRIVATE_INTERNAL_ERROR"
    )

    result = guard.validate(make_output())

    assert (
        "PRIVATE_INTERNAL_ERROR"
        not in result.model_dump_json()
    )

def test_real_guardrails_validation():

    guard = OutputGuard()

    result = guard.validate(make_output())
    assert result.decision == GuardrailDecision.ALLOW
    assert result.reason_code == (
        GuardrailReasonCode.VALIDATION_PASSED
    )

def test_real_guardrails_backend_response():

    guard = OutputGuard()
    result = guard.validate(
        make_output(
            "ACCOUNT_INFORMATION",
            "ACCOUNT_DETAILS_AVAILABLE",
        ),
        trusted_response_types=frozenset(
            {AgentResponseType.ACCOUNT_INFORMATION}
        ),
    )
    assert result.decision == GuardrailDecision.ALLOW