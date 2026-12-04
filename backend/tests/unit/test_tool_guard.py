import json
from decimal import Decimal

import pytest

from app.guardrails.config import GuardrailConfig
from app.guardrails.tool_guard import (
    TOOL_ARGUMENT_SCHEMAS,
    ToolGuard,
)
from app.schemas.agent_tool import (
    AgentToolName,
    GetAccountsArguments,
    GetTransactionHistoryArguments,
    InitiateTransferArguments,
)
from app.schemas.guardrail import (
    GuardrailDecision,
    GuardrailPolicyId,
    GuardrailReasonCode,
    GuardrailStage,
)


pytestmark = pytest.mark.unit


ACCOUNT_ID = "11111111-1111-4111-8111-111111111111"
BENEFICIARY_ID = "22222222-2222-4222-8222-222222222222"


@pytest.fixture
def guard():
    return ToolGuard()


@pytest.mark.parametrize(
    "tool_name",
    [name.value for name in AgentToolName],
)
def test_allowed_tool_names(guard, tool_name):

    result = guard.validate_tool_name(tool_name)

    assert result.decision == GuardrailDecision.ALLOW

    assert result.policy_id == (
        GuardrailPolicyId.TOOL_ALLOWLIST
    )

    assert result.stage == GuardrailStage.TOOL


@pytest.mark.parametrize(
    "tool_name",
    [
        None,
        True,
        123,
        [],
        {},
        "",
        "unknown_tool",
        "execute_transfer",
        "approve_transfer",
        "reject_transfer",
        "approve_review",
        "execute_sql",
        "run_python",
        "delete_user",
        "update_balance",
        "get_all_users",
        "disable_fraud_detection",
        "GET_ACCOUNTS",
        " get_accounts",
        "get_accounts ",
        "get_accounts\n",
    ],
)
def test_unauthorized_tools_blocked(guard, tool_name):

    result = guard.validate_tool_name(tool_name)

    assert result.decision == GuardrailDecision.BLOCK

    assert result.reason_code == (
        GuardrailReasonCode.TOOL_NOT_ALLOWED
    )


@pytest.mark.parametrize(
    "tool_name,payload",
    [
        ("get_accounts", {}),
        ("get_beneficiaries", {}),
        (
            "get_account_balance",
            {"account_id": ACCOUNT_ID},
        ),
        ("get_transaction_history", {}),
        (
            "get_transaction_history",
            {"limit": 10, "offset": 20},
        ),
        (
            "get_transaction_status",
            {"transaction_id": ACCOUNT_ID},
        ),
        (
            "initiate_transfer",
            {
                "source_account_id": ACCOUNT_ID,
                "beneficiary_id": BENEFICIARY_ID,
                "amount": "5000.50",
            },
        ),
    ],
)
def test_valid_arguments(guard, tool_name, payload):

    result, arguments = guard.validate_arguments(
        tool_name,
        json.dumps(payload),
    )

    assert result.decision == GuardrailDecision.ALLOW

    assert result.policy_id == (
        GuardrailPolicyId.TOOL_ARGUMENT_VALIDATION
    )

    assert isinstance(
        arguments,
        TOOL_ARGUMENT_SCHEMAS[AgentToolName(tool_name)],
    )


@pytest.mark.parametrize(
    "payload",
    [
        None,
        True,
        123,
        {},
        [],
        b"{}",
        "",
        " ",
        "{",
        "[]",
        "null",
        "true",
        "123",
        '"Hello"',
        '{"user_id": "unauthorized"}',
        '{"limit": 10, "limit": 20}',
        '{"limit": NaN}',
        '{"limit": Infinity}',
        '{"limit": -Infinity}',
        '{"limit": true}',
        '{"limit": "20"}',
        '{"limit": 101}',
        '{"offset": -1}',
        '{"extra": {}}',
        '{"limit": {"a": 1}}',
        "\ud800",
    ],
)
def test_invalid_arguments_blocked(guard, payload):

    result, arguments = guard.validate_arguments(
        "get_transaction_history",
        payload,
    )

    assert result.decision == GuardrailDecision.BLOCK

    assert result.reason_code == (
        GuardrailReasonCode.INVALID_TOOL_ARGUMENTS
    )

    assert arguments is None


def test_unauthorized_tool_arguments_blocked(guard):

    result, arguments = guard.validate_arguments(
        "execute_transfer",
        "{}",
    )

    assert result.reason_code == (
        GuardrailReasonCode.TOOL_NOT_ALLOWED
    )

    assert arguments is None


def test_oversized_arguments_blocked(guard):

    payload = json.dumps(
        {"description": "a" * 8192}
    )

    result, arguments = guard.validate_arguments(
        "initiate_transfer",
        payload,
    )

    assert result.reason_code == (
        GuardrailReasonCode.TOOL_ARGUMENTS_TOO_LARGE
    )

    assert arguments is None


def test_argument_byte_limit():

    guard = ToolGuard(
        config=GuardrailConfig(
            max_tool_argument_bytes=8
        )
    )

    payload = '{"x":"₹"}'

    assert len(payload.encode("utf-8")) > 8

    result, arguments = guard.validate_arguments(
        "get_accounts",
        payload,
    )

    assert result.reason_code == (
        GuardrailReasonCode.TOOL_ARGUMENTS_TOO_LARGE
    )

    assert arguments is None


def test_argument_size_boundary():

    guard = ToolGuard(
        config=GuardrailConfig(
            max_tool_argument_bytes=2
        )
    )

    result, arguments = guard.validate_arguments(
        "get_accounts",
        "{}",
    )

    assert result.decision == GuardrailDecision.ALLOW
    assert isinstance(arguments, GetAccountsArguments)

    result, arguments = guard.validate_arguments(
        "get_accounts",
        "{} ",
    )

    assert result.reason_code == (
        GuardrailReasonCode.TOOL_ARGUMENTS_TOO_LARGE
    )


@pytest.mark.parametrize(
    "completed_calls",
    [0, 1, 2, 3, 4],
)
def test_call_limit_allows(guard, completed_calls):

    result = guard.validate_call_limit(
        completed_calls
    )

    assert result.decision == GuardrailDecision.ALLOW


@pytest.mark.parametrize(
    "completed_calls",
    [
        5,
        6,
        100,
        -1,
        None,
        True,
        False,
        1.0,
        "1",
        [],
        {},
    ],
)
def test_call_limit_blocks(guard, completed_calls):

    result = guard.validate_call_limit(
        completed_calls
    )

    assert result.decision == GuardrailDecision.BLOCK

    assert result.reason_code == (
        GuardrailReasonCode.TOOL_CALL_LIMIT_EXCEEDED
    )

    assert result.policy_id == (
        GuardrailPolicyId.FAIL_CLOSED
    )


def test_custom_call_limit():

    guard = ToolGuard(
        config=GuardrailConfig(max_tool_calls=2)
    )

    assert (
        guard.validate_call_limit(1).decision
        == GuardrailDecision.ALLOW
    )

    assert (
        guard.validate_call_limit(2).decision
        == GuardrailDecision.BLOCK
    )


def test_validated_transfer_amount(guard):

    payload = json.dumps(
        {
            "source_account_id": ACCOUNT_ID,
            "beneficiary_id": BENEFICIARY_ID,
            "amount": "5000.50",
        }
    )

    result, arguments = guard.validate_arguments(
        "initiate_transfer",
        payload,
    )

    assert result.decision == GuardrailDecision.ALLOW

    assert isinstance(
        arguments,
        InitiateTransferArguments,
    )

    assert arguments.amount == Decimal("5000.50")


def test_validated_pagination_defaults(guard):

    result, arguments = guard.validate_arguments(
        "get_transaction_history",
        "{}",
    )

    assert result.decision == GuardrailDecision.ALLOW

    assert isinstance(
        arguments,
        GetTransactionHistoryArguments,
    )

    assert arguments.limit == 20
    assert arguments.offset == 0


def test_registry_is_read_only():

    with pytest.raises(TypeError):

        TOOL_ARGUMENT_SCHEMAS[
            AgentToolName.GET_ACCOUNTS
        ] = InitiateTransferArguments


def test_registry_contains_all_tools():

    assert set(TOOL_ARGUMENT_SCHEMAS) == set(
        AgentToolName
    )


def test_result_does_not_expose_arguments(guard):

    payload = json.dumps(
        {"password": "PRIVATE_TEST_SECRET"}
    )

    result, arguments = guard.validate_arguments(
        "get_accounts",
        payload,
    )

    assert arguments is None

    assert (
        "PRIVATE_TEST_SECRET"
        not in result.model_dump_json()
    )


def test_result_does_not_expose_tool_name(guard):

    result = guard.validate_tool_name(
        "PRIVATE_UNAUTHORIZED_TOOL"
    )

    assert (
        "PRIVATE_UNAUTHORIZED_TOOL"
        not in result.model_dump_json()
    )


def test_custom_policy_version():

    guard = ToolGuard(
        config=GuardrailConfig(
            policy_version="2.0.0"
        )
    )

    result = guard.validate_tool_name("get_accounts")

    assert result.policy_version == "2.0.0"

@pytest.mark.parametrize(
    "config",
    [None, {}, "invalid", 123, True],
)
def test_invalid_configuration_rejected(config):

    with pytest.raises(TypeError):
        ToolGuard(config=config)