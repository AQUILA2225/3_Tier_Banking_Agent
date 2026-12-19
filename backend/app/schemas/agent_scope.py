"""Banking scope classification contracts."""

from enum import Enum

from pydantic import BaseModel, ConfigDict, model_validator


class BankingScope(str, Enum):
    IN_SCOPE = "IN_SCOPE"
    OUT_OF_SCOPE = "OUT_OF_SCOPE"
    AMBIGUOUS = "AMBIGUOUS"


class ScopeReason(str, Enum):
    SUPPORTED_BANKING_REQUEST = "SUPPORTED_BANKING_REQUEST"
    GREETING = "GREETING"
    UNSUPPORTED_REQUEST = "UNSUPPORTED_REQUEST"
    MIXED_SCOPE_REQUEST = "MIXED_SCOPE_REQUEST"
    CLARIFICATION_REQUIRED = "CLARIFICATION_REQUIRED"
    INVALID_INPUT = "INVALID_INPUT"


_SCOPE_REASONS = {
    BankingScope.IN_SCOPE: frozenset({
        ScopeReason.SUPPORTED_BANKING_REQUEST,
        ScopeReason.GREETING,
    }),
    BankingScope.OUT_OF_SCOPE: frozenset({
        ScopeReason.UNSUPPORTED_REQUEST,
        ScopeReason.MIXED_SCOPE_REQUEST,
    }),
    BankingScope.AMBIGUOUS: frozenset({
        ScopeReason.CLARIFICATION_REQUIRED,
        ScopeReason.INVALID_INPUT,
    }),
}


class ScopeClassification(BaseModel):
    """Immutable result without raw customer information."""

    model_config = ConfigDict(
        frozen=True,
        extra="forbid",
        strict=True,
        hide_input_in_errors=True,
        revalidate_instances="always",
    )

    scope: BankingScope
    reason: ScopeReason

    @model_validator(mode="after")
    def validate_scope_reason(self):
        if self.reason not in _SCOPE_REASONS[self.scope]:
            raise ValueError("Invalid scope and reason combination.")

        return self