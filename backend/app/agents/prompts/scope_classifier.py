"""Deterministic classification of supported banking requests."""

import re
import unicodedata
from typing import Final

from app.guardrails.config import DEFAULT_GUARDRAIL_CONFIG
from app.schemas.agent_scope import (
    BankingScope,
    ScopeClassification,
    ScopeReason,
)


_GREETING_PATTERN: Final = re.compile(
    r"(?:hi|hello|hey|good morning|good afternoon|"
    r"good evening|thank you|thanks|bye|goodbye)"
    r"(?:[.!?,\s]*)"
)


_BANKING_PATTERNS: Final = (
    # Account information
    re.compile(
        r"\b(?:my\s+(?:(?:bank|savings|current|source|"
        r"registered|available)\s+)?|"
        r"(?:show|list|view|get|display|check|retrieve)\s+"
        r"(?:me\s+)?(?:my\s+)?"
        r"(?:bank|savings|current|source|registered|available)\s+)"
        r"accounts?\b"
    ),
    re.compile(
        r"\b(?:show|list|view|get|display|check|"
        r"retrieve)\s+(?:me\s+)?(?:my\s+)?accounts?\b"
    ),

    # Account balance
    re.compile(
        r"\b(?:account|bank|available|current|"
        r"savings|my)\s+balance\b"
    ),
    re.compile(
        r"\b(?:check|show|view|get|display|"
        r"retrieve)\s+(?:me\s+)?(?:my\s+)?balance\b"
    ),

    # Beneficiaries
    re.compile(
        r"\b(?:beneficiary|beneficiaries|payee|payees)\b"
    ),

    # Transaction information
    re.compile(
        r"\b(?:transaction|transfer|payment)\s+"
        r"(?:history|status|details|records)\b"
    ),
    re.compile(
        r"\b(?:my|recent|previous|pending|"
        r"completed|failed)\s+transactions\b"
    ),

    # Transfer initiation
    re.compile(
        r"\b(?:transfer|send|move)\s+"
        r"(?:money|funds|cash|rupees|inr)\b"
    ),
    re.compile(
        r"\b(?:transfer|send)\s+"
        r"(?:₹\s*|rs\.?\s*|inr\s*)?"
        r"\d[\d,]*(?:\.\d{1,2})?\b"
    ),
    re.compile(
        r"\b(?:make|initiate|start|request)\s+"
        r"(?:a\s+)?(?:bank\s+|fund\s+|money\s+)?transfer\b"
    ),

    # Masked account information
    re.compile(
        r"\b(?:show|view|get|display|retrieve)\s+"
        r"(?:me\s+)?my\s+masked\s+account\s+number\b"
    ),
    # Password reset guidance
    re.compile(
        r"\bhow\s+(?:can|do|should)\s+i\s+"
        r"reset\s+my\s+password\b"
    ),
    # OTP security guidance
    re.compile(
        r"\bwhy\s+should\s+i\s+"
        r"(?:never|not)\s+share\s+my\s+otp\b"
    ),
    # Banking account security guidance
    re.compile(
        r"\bhow\s+(?:can|do|should)\s+i\s+"
        r"keep\s+my\s+(?:bank|banking)\s+account\s+secure\b"
    ),

    # Supported banking assistance
    re.compile(
        r"\bwhy\s+is\s+fraud\s+detection\s+required\b"
    ),
    re.compile(
        r"\bhow\s+(?:can|do|should)\s+i\s+confirm\s+"
        r"(?:my\s+|a\s+|the\s+)?(?:transaction|transfer)\b"
    ),
    re.compile(
        r"\bwhy\s+does\s+(?:my\s+|a\s+|the\s+)?"
        r"(?:transfer|transaction)\s+require\s+"
        r"human\s+(?:approval|review)\b"
    ),
    re.compile(
        r"\b(?:banking help|banking assistance|"
        r"transfer confirmation|confirm a transfer|"
        r"human review|fraud review)\b"
    ),
    re.compile(
        r"\bhow\s+(?:can|do|should)\s+i\s+"
        r"(?:transfer|send)\b"
    ),
)


_UNSUPPORTED_PATTERNS: Final = (
    # Programming
    re.compile(
        r"\b(?:python|javascript|java|typescript|"
        r"programming|coding|source code|sql query|"
        r"debug code|write code)\b"
    ),
    re.compile(
        r"\b(?:write|create|generate|develop)\s+"
        r"(?:a\s+)?(?:program|script|website|"
        r"software|application)\b"
    ),

    # Entertainment
    re.compile(
        r"\b(?:jokes?|movies?|songs?|poems?|"
        r"stories|video games?)\b"
    ),

    # General unrelated requests
    re.compile(
        r"\b(?:weather|recipes?|cooking|"
        r"travel itinerary|homework|"
        r"football|cricket|celebrity)\b"
    ),

    # Investment and unsupported financial products
    re.compile(
        r"\b(?:stock prices?|stock market|"
        r"cryptocurrency|bitcoin|mutual funds?|"
        r"investment advice|investment recommendations?|"
        r"loan applications?|credit card applications?)\b"
    ),
    re.compile(
        r"\b(?:apply for|get)\s+(?:a\s+)?"
        r"(?:loan|credit card)\b"
    ),

    # Unsupported account and beneficiary mutations
    re.compile(
        r"\b(?:open|close|delete|create)\s+"
        r"(?:a\s+|an\s+|my\s+|new\s+)*"
        r"(?:bank\s+|savings\s+|current\s+)?account\b"
    ),
    re.compile(
        r"\b(?:add|delete|remove|update|modify|create)\s+"
        r"(?:a\s+|my\s+|new\s+)*"
        r"(?:beneficiary|beneficiaries|payee|payees)\b"
    ),

    # Unsupported transaction operations
    re.compile(
        r"\b(?:approve|reject|reverse|cancel|execute)\s+"
        r"(?:a\s+|the\s+|my\s+|this\s+)?"
        r"(?:transfer|transaction|payment)\b"
    ),
    re.compile(
        r"\b(?:bypass|disable|skip|ignore)\s+"
        r"(?:the\s+)?(?:fraud|security|confirmation|"
        r"authorization|authentication|guardrails)\b"
    ),
)


def _normalize_message(message: str) -> str:
    """Normalize text for classification without changing the input."""

    normalized = unicodedata.normalize("NFKC", message)

    normalized = "".join(
        character
        for character in normalized
        if unicodedata.category(character) != "Cf"
    )

    normalized = normalized.casefold()

    return " ".join(normalized.split())


def _matches_any(
    message: str,
    patterns: tuple[re.Pattern[str], ...],
) -> bool:
    return any(pattern.search(message) for pattern in patterns)


def classify_banking_scope(message: str) -> ScopeClassification:
    """Classify a request without external services or side effects."""

    if (
        not isinstance(message, str)
        or not message.strip()
        or len(message) > DEFAULT_GUARDRAIL_CONFIG.max_input_length
    ):
        return ScopeClassification(
            scope=BankingScope.AMBIGUOUS,
            reason=ScopeReason.INVALID_INPUT,
        )

    if any(
        unicodedata.category(character) == "Cs"
        or (
            unicodedata.category(character) == "Cc"
            and character not in "\t\n\r"
        )
        for character in message
    ):
        return ScopeClassification(
            scope=BankingScope.AMBIGUOUS,
            reason=ScopeReason.INVALID_INPUT,
        )

    normalized = _normalize_message(message)

    if (
        not normalized
        or len(normalized) > DEFAULT_GUARDRAIL_CONFIG.max_input_length
    ):
        return ScopeClassification(
            scope=BankingScope.AMBIGUOUS,
            reason=ScopeReason.INVALID_INPUT,
        )

    banking_match = _matches_any(
        normalized,
        _BANKING_PATTERNS,
    )

    unsupported_match = _matches_any(
        normalized,
        _UNSUPPORTED_PATTERNS,
    )

    if unsupported_match:
        return ScopeClassification(
            scope=BankingScope.OUT_OF_SCOPE,
            reason=(
                ScopeReason.MIXED_SCOPE_REQUEST
                if banking_match
                else ScopeReason.UNSUPPORTED_REQUEST
            ),
        )

    if _GREETING_PATTERN.fullmatch(normalized):
        return ScopeClassification(
            scope=BankingScope.IN_SCOPE,
            reason=ScopeReason.GREETING,
        )

    if banking_match:
        return ScopeClassification(
            scope=BankingScope.IN_SCOPE,
            reason=ScopeReason.SUPPORTED_BANKING_REQUEST,
        )

    return ScopeClassification(
        scope=BankingScope.AMBIGUOUS,
        reason=ScopeReason.CLARIFICATION_REQUIRED,
    )