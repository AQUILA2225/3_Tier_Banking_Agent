import logging
import os
from pathlib import Path
from typing import Literal

from google import genai
from google.genai import errors, types
from langchain_core.tools import tool
from langchain_google_genai import ChatGoogleGenerativeAI
from pydantic import BaseModel, Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


PROJECT_ROOT = Path(__file__).resolve().parents[2]

os.environ["LANGSMITH_TRACING"] = "false"
os.environ["LANGCHAIN_TRACING_V2"] = "false"
os.environ["OTEL_SDK_DISABLED"] = "true"

logging.disable(logging.CRITICAL)


class GeminiSmokeSettings(BaseSettings):
    google_api_key: SecretStr
    gemini_model: str = Field(min_length=1)
    gemini_temperature: float = Field(ge=0, le=2)
    gemini_timeout_seconds: int = Field(gt=0, le=120)
    gemini_max_retries: int = Field(ge=0, le=1)

    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
        hide_input_in_errors=True,
    )


class BankingIntent(BaseModel):
    intent: Literal[
        "CHECK_BALANCE",
        "TRANSFER_MONEY",
        "VIEW_TRANSACTIONS",
    ]


@tool
def get_demo_balance(account_alias: str) -> str:
    """Retrieve a synthetic account balance for smoke testing."""
    return "Synthetic balance: INR 1000.00"


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def test_configuration() -> GeminiSmokeSettings:
    settings = GeminiSmokeSettings()

    require(
        bool(settings.google_api_key.get_secret_value().strip()),
        "Missing Gemini API key.",
    )

    print("[PASS] Test 1: Configuration")
    print(f"Model: {settings.gemini_model}")

    return settings


def test_gemini_sdk(settings: GeminiSmokeSettings) -> None:
    with genai.Client(
        api_key=settings.google_api_key.get_secret_value(),
        vertexai=False,
        http_options=types.HttpOptions(
            timeout=settings.gemini_timeout_seconds * 1000,
            retry_options=types.HttpRetryOptions(attempts=1),
        ),
    ) as client:
        response = client.models.generate_content(
            model=settings.gemini_model,
            contents="Reply with exactly: GEMINI_OK",
            config=types.GenerateContentConfig(
                temperature=settings.gemini_temperature,
            ),
        )

        require(
            bool(response.text)
            and response.text.strip() == "GEMINI_OK",
            "Unexpected Gemini response.",
        )

    print("[PASS] Test 2: Gemini SDK connectivity")


def create_chat_model(
    settings: GeminiSmokeSettings,
) -> ChatGoogleGenerativeAI:
    return ChatGoogleGenerativeAI(
        model=settings.gemini_model,
        google_api_key=settings.google_api_key.get_secret_value(),
        vertexai=False,
        temperature=settings.gemini_temperature,
        timeout=settings.gemini_timeout_seconds,
        max_retries=0,
    )


def test_langchain(llm: ChatGoogleGenerativeAI) -> None:
    response = llm.invoke(
        "Reply with exactly: LANGCHAIN_OK"
    )

    text = response.text

    require(
        isinstance(text, str)
        and text.strip() == "LANGCHAIN_OK",
        "Unexpected LangChain response.",
    )

    print("[PASS] Test 3: LangChain integration")


def test_structured_output(
    llm: ChatGoogleGenerativeAI,
) -> None:
    structured_llm = llm.with_structured_output(
        BankingIntent,
        method="json_schema",
    )

    result = structured_llm.invoke(
        "Classify this banking request: "
        "What is my account balance?"
    )

    require(
        isinstance(result, BankingIntent),
        "Invalid structured response.",
    )

    require(
        result.intent == "CHECK_BALANCE",
        "Incorrect banking intent.",
    )

    print("[PASS] Test 4: Structured output")


def test_function_calling(
    llm: ChatGoogleGenerativeAI,
) -> None:
    tool_llm = llm.bind_tools(
        [get_demo_balance],
        tool_choice="get_demo_balance",
    )

    response = tool_llm.invoke(
        "Call get_demo_balance using account_alias "
        "demo-savings."
    )

    require(
        len(response.tool_calls) == 1,
        "Expected exactly one tool call.",
    )

    tool_call = response.tool_calls[0]

    require(
        tool_call["name"] == "get_demo_balance",
        "Unexpected tool name.",
    )

    require(
        tool_call["args"] == {
            "account_alias": "demo-savings"
        },
        "Unexpected tool arguments.",
    )

    # The proposed tool call is inspected, not executed.
    print("[PASS] Test 5: Function calling")


def main() -> int:
    current_test = "Configuration"

    try:
        print("=" * 50)
        print("GEMINI AND LANGCHAIN SMOKE TEST")
        print("=" * 50)

        settings = test_configuration()

        current_test = "Gemini SDK connectivity"
        test_gemini_sdk(settings)

        current_test = "LangChain integration"
        llm = create_chat_model(settings)
        test_langchain(llm)

        current_test = "Structured output"
        test_structured_output(llm)

        current_test = "Function calling"
        test_function_calling(llm)

        print("=" * 50)
        print("RESULT: ALL 5 SMOKE TESTS PASSED")
        print("=" * 50)

        return 0

    except errors.APIError as exc:
        print(f"[FAIL] {current_test}")
        print(f"Error type: {type(exc).__name__}")

        code = getattr(exc, "code", None)
        status = getattr(exc, "status", None)

        print(f"HTTP status code: {code}")

        allowed_statuses = {
            "INVALID_ARGUMENT",
            "UNAUTHENTICATED",
            "PERMISSION_DENIED",
            "NOT_FOUND",
            "RESOURCE_EXHAUSTED",
            "INTERNAL",
            "UNAVAILABLE",
            "DEADLINE_EXCEEDED",
            "UNKNOWN",
        }

        safe_status = (
            status
            if isinstance(status, str)
            and status in allowed_statuses
            else "UNKNOWN"
        )

        print(f"API status: {safe_status}")

        error_messages = {
            400: "Invalid request or configuration.",
            401: "Authentication failed.",
            403: "API access denied.",
            404: "Requested model or resource not found.",
            429: "Rate limit or quota exceeded.",
            500: "Internal server error.",
            502: "Bad gateway.",
            503: "Service temporarily unavailable.",
            504: "Gateway timeout.",
        }

        print(
            "Diagnostic message: "
            + error_messages.get(
                code, "Unclassified API error."
            )
        )

        retryable = code in {429, 500, 502, 503, 504}

        print(f"Potentially retryable: {retryable}")
        print("Smoke testing stopped.")

        return 1

    except Exception as exc:
        print(f"[FAIL] {current_test}")
        print(f"Error type: {type(exc).__name__}")
        print("Smoke testing stopped.")

        return 1


if __name__ == "__main__":
    raise SystemExit(main())