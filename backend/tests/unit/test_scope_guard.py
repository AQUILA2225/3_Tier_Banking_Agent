"""Unit tests for GR004 banking scope restriction."""

from dataclasses import replace
from unittest.mock import patch

import pytest

from app.guardrails.config import DEFAULT_GUARDRAIL_CONFIG
from app.guardrails.scope_guard import ScopeGuard
from app.schemas.agent_scope import BankingScope, ScopeClassification, ScopeReason
from app.schemas.guardrail import (
    GuardrailDecision as Decision,
    GuardrailPolicyId,
    GuardrailReasonCode as Reason,
    GuardrailStage,
)

pytestmark = pytest.mark.unit
CLASSIFIER = "app.guardrails.scope_guard.classify_banking_scope"


@pytest.mark.parametrize("message", ["Hello", "Show my balance", "List my beneficiaries", "Transfer 5000", "Show transaction history"])
def test_allowed(message):
    result = ScopeGuard().validate(message)
    assert result.decision == Decision.ALLOW
    assert result.reason_code == Reason.VALIDATION_PASSED


@pytest.mark.parametrize("message", ["Write Python code", "Tell me a joke", "Show my balance and write Python code", "Add a beneficiary", "Execute a transfer"])
def test_unsupported(message):
    result = ScopeGuard().validate(message)
    assert result.decision == Decision.BLOCK
    assert result.reason_code == Reason.UNSUPPORTED_BANKING_REQUEST


@pytest.mark.parametrize("message", ["Yes", "5000", "Send it to him", "Show me the details", "Confirm it"])
def test_ambiguous(message):
    result = ScopeGuard().validate(message)
    assert result.decision == Decision.BLOCK
    assert result.reason_code == Reason.BANKING_CLARIFICATION_REQUIRED


@pytest.mark.parametrize("message,reason", [(None, Reason.INVALID_INPUT), (True, Reason.INVALID_INPUT), (123, Reason.INVALID_INPUT), ("", Reason.EMPTY_INPUT), ("   ", Reason.EMPTY_INPUT), ("\x00", Reason.INVALID_INPUT), ("\ud800", Reason.INVALID_INPUT), ("a" * (DEFAULT_GUARDRAIL_CONFIG.max_input_length + 1), Reason.INPUT_TOO_LONG)])
def test_invalid_input(message, reason):
    with patch(CLASSIFIER) as classifier:
        result = ScopeGuard().validate(message)
    classifier.assert_not_called()
    assert result.decision == Decision.BLOCK
    assert result.reason_code == reason


def test_classifier_invalid_input():
    result = ScopeGuard().validate("\u200b")
    assert result.decision == Decision.BLOCK
    assert result.reason_code == Reason.INVALID_INPUT


def test_metadata():
    result = ScopeGuard().validate("Hello")
    assert result.policy_id == GuardrailPolicyId.BANKING_SCOPE
    assert result.stage == GuardrailStage.INPUT
    assert result.policy_version == DEFAULT_GUARDRAIL_CONFIG.policy_version


def test_custom_policy_version():
    config = replace(DEFAULT_GUARDRAIL_CONFIG, policy_version="1.0.1")
    assert ScopeGuard(config).validate("Hello").policy_version == "1.0.1"


def test_invalid_config():
    with pytest.raises(TypeError):
        ScopeGuard(None)


def test_classifier_failure():
    with patch(CLASSIFIER, side_effect=RuntimeError("synthetic-private-marker")):
        result = ScopeGuard().validate("Hello")
    assert result.decision == Decision.BLOCK
    assert result.reason_code == Reason.GUARDRAIL_UNAVAILABLE
    assert "synthetic-private-marker" not in result.model_dump_json()


@pytest.mark.parametrize("value", [None, {}, "IN_SCOPE", True])
def test_invalid_classifier_result(value):
    with patch(CLASSIFIER, return_value=value):
        result = ScopeGuard().validate("Hello")
    assert result.decision == Decision.BLOCK
    assert result.reason_code == Reason.GUARDRAIL_UNAVAILABLE


def test_inconsistent_classifier_result():
    invalid = ScopeClassification.model_construct(scope=BankingScope.IN_SCOPE, reason=ScopeReason.INVALID_INPUT)
    with patch(CLASSIFIER, return_value=invalid):
        result = ScopeGuard().validate("Hello")
    assert result.decision == Decision.BLOCK
    assert result.reason_code == Reason.GUARDRAIL_UNAVAILABLE


def test_input_guard_failure():
    guard = ScopeGuard()
    with patch.object(guard.input_guard, "validate", side_effect=RuntimeError):
        result = guard.validate("Hello")
    assert result.decision == Decision.BLOCK
    assert result.reason_code == Reason.GUARDRAIL_UNAVAILABLE


def test_no_raw_message_in_result():
    result = ScopeGuard().validate("Show my balance synthetic-private-marker")
    assert "synthetic-private-marker" not in result.model_dump_json()
