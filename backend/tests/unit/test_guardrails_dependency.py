from importlib.metadata import version

import pytest
from pydantic import BaseModel, Field


pytestmark = pytest.mark.unit


class GuardrailsSmokeResponse(BaseModel):
    message: str = Field(min_length=1)


def test_guardrails_ai_version():
    assert version("guardrails-ai") == "0.11.0"


def test_guardrails_ai_import():
    from guardrails import Guard

    assert callable(Guard)


def test_guardrails_pydantic_integration(monkeypatch):
    monkeypatch.setenv("OTEL_SDK_DISABLED", "true")

    from guardrails import Guard

    guard = Guard.for_pydantic(
        output_class=GuardrailsSmokeResponse
    )

    result = guard.parse(
        '{"message": "Banking guardrails ready"}',
        num_reasks=0,
    )

    assert result.validation_passed is True
    assert result.validated_output == {
        "message": "Banking guardrails ready"
    }


def test_guardrails_rejects_missing_required_field(monkeypatch):
    monkeypatch.setenv("OTEL_SDK_DISABLED", "true")

    from guardrails import Guard

    guard = Guard.for_pydantic(
        output_class=GuardrailsSmokeResponse
    )

    result = guard.parse(
        "{}",
        num_reasks=0,
    )

    assert result.validation_passed is False