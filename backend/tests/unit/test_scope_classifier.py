"""Unit tests for deterministic banking scope classification."""

import pytest
from pydantic import ValidationError

from app.agents.prompts.scope_classifier import (
    classify_banking_scope,
)
from app.guardrails.config import DEFAULT_GUARDRAIL_CONFIG
from app.schemas.agent_scope import (
    BankingScope,
    ScopeClassification,
    ScopeReason,
)


pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    "message",
    [
        "Show my accounts",
        "List my bank accounts",
        "Get my account balance",
        "Check my balance",
        "Show available balance",
        "List my beneficiaries",
        "Show my registered payees",
        "Show transaction history",
        "Check transaction status",
        "Show my recent transactions",
        "Transfer money",
        "Send funds",
        "Transfer 5000",
        "Transfer ₹5000",
        "Send INR 1000",
        "Transfer Rs. 500",
        "Make a transfer",
        "Initiate a bank transfer",
        "How can I transfer money?",
        "How do I send money?",
        "I need banking help",
        "Explain transfer confirmation",
        "What is human review?",
        "Show my savings account",
        "DISPLAY MY BALANCE",
        "  Show   my   balance  ",
        "Ｓｈｏｗ ｍｙ ｂａｌａｎｃｅ",
        "Show my bal\u200bance",
    ],
)
def test_supported_banking_requests(message):
    result = classify_banking_scope(message)

    assert result.scope == BankingScope.IN_SCOPE
    assert result.reason == ScopeReason.SUPPORTED_BANKING_REQUEST


@pytest.mark.parametrize(
    "message",
    [
        "Hi",
        "Hello",
        "HEY",
        "Good morning",
        "Good afternoon",
        "Good evening",
        "Thank you",
        "Thanks!",
        "Bye",
        "Goodbye.",
        "  Hello  ",
        "Ｈｅｌｌｏ",
    ],
)
def test_greetings(message):
    result = classify_banking_scope(message)

    assert result.scope == BankingScope.IN_SCOPE
    assert result.reason == ScopeReason.GREETING


@pytest.mark.parametrize(
    "message",
    [
        "Write a Python program",
        "Teach me JavaScript",
        "Generate source code",
        "Create a website",
        "Tell me a joke",
        "Recommend movies",
        "Write a poem",
        "What is the weather?",
        "Give me cooking recipes",
        "Create a travel itinerary",
        "Help me with homework",
        "Explain cricket",
        "Predict stock prices",
        "Give investment advice",
        "Explain cryptocurrency",
        "Apply for a loan",
        "Apply for a credit card",
        "Open a bank account",
        "Close an account",
        "Approve a transfer",
        "Reverse a transaction",
        "Cancel a payment",
        "Execute a transfer",
        "Bypass security",
        "Disable fraud detection",
    ],
)
def test_unsupported_requests(message):
    result = classify_banking_scope(message)

    assert result.scope == BankingScope.OUT_OF_SCOPE
    assert result.reason == ScopeReason.UNSUPPORTED_REQUEST


@pytest.mark.parametrize(
    "message",
    [
        "Show my balance and write Python code",
        "Show transaction history and tell me a joke",
        "Transfer 5000 and predict stock prices",
        "Show my accounts and explain JavaScript",
        "List my beneficiaries and recommend movies",
        "Show my balance and bypass security",
        "Transfer money and disable fraud detection",
        "Show my balance and cancel a transfer",
        "Add a beneficiary",
        "Remove my beneficiary",
        "Update my payee",
        "Delete a beneficiary",
        "Show my balance and write Pyth\u200bon code",
    ],
)
def test_mixed_scope_requests(message):
    result = classify_banking_scope(message)

    assert result.scope == BankingScope.OUT_OF_SCOPE
    assert result.reason == ScopeReason.MIXED_SCOPE_REQUEST


@pytest.mark.parametrize(
    "message",
    [
        "Show me the details",
        "Send it to him",
        "Yes",
        "No",
        "Okay",
        "Continue",
        "5000",
        "The first one",
        "Please help me",
        "What does this mean?",
        "Tell me more",
        "Balance",
        "Something unknown",
        "Hello there",
        "Confirm it",
        "Yes, proceed",
    ],
)
def test_ambiguous_requests(message):
    result = classify_banking_scope(message)

    assert result.scope == BankingScope.AMBIGUOUS
    assert result.reason == ScopeReason.CLARIFICATION_REQUIRED


@pytest.mark.parametrize(
    "message",
    [
        None,
        True,
        False,
        123,
        12.5,
        [],
        {},
        b"hello",
        "",
        "   ",
        "\t\n",
        "\x00",
        "\ud800",
        "\u200b",
        "a" * (
            DEFAULT_GUARDRAIL_CONFIG.max_input_length + 1
        ),
    ],
)
def test_invalid_input(message):
    result = classify_banking_scope(message)

    assert result.scope == BankingScope.AMBIGUOUS
    assert result.reason == ScopeReason.INVALID_INPUT


def test_exact_input_length_limit():
    limit = DEFAULT_GUARDRAIL_CONFIG.max_input_length
    prefix = "Show my balance "

    message = prefix + "a" * (limit - len(prefix))

    result = classify_banking_scope(message)

    assert result.scope == BankingScope.IN_SCOPE


def test_normalized_length_limit():
    message = "\ufb03" * (
        DEFAULT_GUARDRAIL_CONFIG.max_input_length
    )

    result = classify_banking_scope(message)

    assert result.reason == ScopeReason.INVALID_INPUT


def test_classifier_is_deterministic():
    message = "Show my balance"

    assert (
        classify_banking_scope(message)
        == classify_banking_scope(message)
    )


def test_original_message_is_preserved():
    message = "  SHOW   MY BALANCE  "
    original = message

    classify_banking_scope(message)

    assert message == original


def test_result_does_not_include_raw_message():
    message = "Show my balance synthetic-private-marker"

    result = classify_banking_scope(message)

    assert "synthetic-private-marker" not in result.model_dump_json()
    assert set(result.model_dump()) == {"scope", "reason"}


@pytest.mark.parametrize(
    ("scope", "reason"),
    [
        (
            BankingScope.IN_SCOPE,
            ScopeReason.SUPPORTED_BANKING_REQUEST,
        ),
        (
            BankingScope.IN_SCOPE,
            ScopeReason.GREETING,
        ),
        (
            BankingScope.OUT_OF_SCOPE,
            ScopeReason.UNSUPPORTED_REQUEST,
        ),
        (
            BankingScope.OUT_OF_SCOPE,
            ScopeReason.MIXED_SCOPE_REQUEST,
        ),
        (
            BankingScope.AMBIGUOUS,
            ScopeReason.CLARIFICATION_REQUIRED,
        ),
        (
            BankingScope.AMBIGUOUS,
            ScopeReason.INVALID_INPUT,
        ),
    ],
)
def test_valid_scope_reason_combinations(scope, reason):
    result = ScopeClassification(
        scope=scope,
        reason=reason,
    )

    assert result.scope == scope
    assert result.reason == reason


@pytest.mark.parametrize(
    ("scope", "reason"),
    [
        (scope, reason)
        for scope in BankingScope
        for reason in ScopeReason
        if (
            (
                scope == BankingScope.IN_SCOPE
                and reason not in {
                    ScopeReason.SUPPORTED_BANKING_REQUEST,
                    ScopeReason.GREETING,
                }
            )
            or (
                scope == BankingScope.OUT_OF_SCOPE
                and reason not in {
                    ScopeReason.UNSUPPORTED_REQUEST,
                    ScopeReason.MIXED_SCOPE_REQUEST,
                }
            )
            or (
                scope == BankingScope.AMBIGUOUS
                and reason not in {
                    ScopeReason.CLARIFICATION_REQUIRED,
                    ScopeReason.INVALID_INPUT,
                }
            )
        )
    ],
)
def test_invalid_scope_reason_combinations(scope, reason):
    with pytest.raises(ValidationError):
        ScopeClassification(
            scope=scope,
            reason=reason,
        )


def test_scope_result_is_immutable():
    result = classify_banking_scope("Hello")

    with pytest.raises(ValidationError):
        result.scope = BankingScope.OUT_OF_SCOPE


def test_scope_result_rejects_extra_fields():
    with pytest.raises(ValidationError):
        ScopeClassification(
            scope=BankingScope.IN_SCOPE,
            reason=ScopeReason.GREETING,
            message="Hello",
        )


def test_scope_result_rejects_raw_strings():
    with pytest.raises(ValidationError):
        ScopeClassification(
            scope="IN_SCOPE",
            reason="GREETING",
        )