import asyncio
import inspect
import sys
from pathlib import Path
from time import monotonic


BACKEND_ROOT = Path(__file__).resolve().parents[1]

if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))


from langchain_core.messages import HumanMessage, SystemMessage
from langchain_google_genai import ChatGoogleGenerativeAI

from app.agents.llm.deadline import ExecutionDeadline
from app.agents.llm.gemini_client import GeminiClient
from app.agents.llm.retry_policy import LLMCallBudget
from app.core.config import get_settings
from app.schemas.agent_error import AgentErrorCode, AgentException
from app.schemas.agent_output import (
    AgentMessageCode,
    AgentOutput,
    AgentResponseType,
)


def require(condition: bool) -> None:
    if not condition:
        raise RuntimeError("Verification condition failed.")


def inspect_provider_retry_configuration() -> None:
    """Inspect relevant installed package implementation."""

    print("\nPROVIDER IMPLEMENTATION INSPECTION")

    keywords = (
        "max_retries",
        "retry_options",
        "HttpRetryOptions",
        "attempts=",
        "except ",
        "raise ",
        "from e",
        "from exc",
    )

    try:
        source = inspect.getsource(
            ChatGoogleGenerativeAI
        )

        matches = [
            (number, line.strip())
            for number, line in enumerate(
                source.splitlines(),
                start=1,
            )
            if any(
                keyword in line
                for keyword in keywords
            )
        ]

        for number, line in matches:
            print(f"Line {number}: {line}")

        print(
            "[INFO] Source inspection completed."
        )

    except (OSError, TypeError):
        print(
            "[INFO] Provider source unavailable."
        )

    print(
        "[INFO] Retry configuration requires "
        "manual verification."
    )


async def run_verification() -> None:
    print("=" * 60)
    print("GEMINI CLIENT LIVE VERIFICATION")
    print("=" * 60)

    config = get_settings()

    # Test 1: Configuration

    config.require_google_api_key()

    require(config.gemini_timeout_seconds > 0)

    require(
        config.gemini_timeout_seconds
        <= config.agent_deadline_seconds
    )

    require(
        0 <= config.gemini_max_retries <= 1
    )

    require(
        1 <= config.agent_max_llm_calls <= 6
    )

    print("[PASS] Test 1: Configuration")

    print(f"Model: {config.gemini_model}")

    print(
        "Invocation timeout: "
        f"{config.gemini_timeout_seconds}s"
    )

    print(
        "Execution deadline: "
        f"{config.agent_deadline_seconds}s"
    )

    print(
        f"Maximum retries: {config.gemini_max_retries}"
    )

    print(
        f"Maximum calls: {config.agent_max_llm_calls}"
    )

    # Test 2: Client initialization

    client = GeminiClient(config)

    require(isinstance(client, GeminiClient))

    print("[PASS] Test 2: Client initialization")

    # Test 3: Execution context

    deadline = client.create_deadline()
    budget = client.create_call_budget()

    require(isinstance(deadline, ExecutionDeadline))
    require(isinstance(budget, LLMCallBudget))

    require(deadline.remaining_seconds > 0)
    require(budget.used_calls == 0)

    require(
        budget.remaining_calls
        == config.agent_max_llm_calls
    )

    print("[PASS] Test 3: Deadline and call budget")

    # Test 4: Actual Gemini structured invocation

    messages = [
        SystemMessage(
            content=(
                "You are a synthetic banking assistant "
                "used for software verification. "
                "Classify a greeting using "
                "response_type GENERAL_RESPONSE and "
                "message_code GREETING. "
                "Do not perform banking operations."
            )
        ),
        HumanMessage(
            content="Hello"
        ),
    ]

    started_at = monotonic()

    result = await client.invoke_structured(
        messages,
        deadline=deadline,
        budget=budget,
    )

    elapsed = monotonic() - started_at

    require(isinstance(result, AgentOutput))

    require(
        result.response_type
        == AgentResponseType.GENERAL_RESPONSE
    )

    require(
        result.message_code
        == AgentMessageCode.GREETING
    )

    print("[PASS] Test 4: Live structured invocation")

    print(
        f"Response type: {result.response_type.value}"
    )

    print(
        f"Message code: {result.message_code.value}"
    )

    print(f"Elapsed time: {elapsed:.2f}s")

    # Test 5: Call accounting

    require(
        1 <= budget.used_calls
        <= min(
            config.agent_max_llm_calls,
            config.gemini_max_retries + 1,
        )
    )

    require(
        budget.remaining_calls
        == config.agent_max_llm_calls - budget.used_calls
    )

    print("[PASS] Test 5: LLM call accounting")

    print(f"Used attempts: {budget.used_calls}")
    print(f"Remaining calls: {budget.remaining_calls}")

    print(
        "Remaining deadline: "
        f"{deadline.remaining_seconds:.2f}s"
    )

    # Test 6: Structured output safety

    serialized = result.model_dump()

    require(
        set(serialized)
        == {"response_type", "message_code"}
    )

    print("[PASS] Test 6: Structured output safety")

    # Test 7: Expired deadline rejection
    # No additional provider invocation expected.

    expired_deadline = ExecutionDeadline(0.01)

    await asyncio.sleep(0.02)

    used_before = budget.used_calls

    try:
        await client.invoke_structured(
            messages,
            deadline=expired_deadline,
            budget=budget,
        )

    except AgentException as error:
        require(
            error.code == AgentErrorCode.TIMEOUT.value
        )

        require(error.status_code == 504)

    else:
        raise RuntimeError(
            "Expired deadline was not rejected."
        )

    require(budget.used_calls == used_before)

    print("[PASS] Test 7: Expired deadline rejection")

    # Test 8: Exhausted call budget rejection
    # No additional provider invocation expected.

    exhausted_budget = LLMCallBudget(1)

    exhausted_budget.consume()

    try:
        await client.invoke_structured(
            messages,
            deadline=client.create_deadline(),
            budget=exhausted_budget,
        )

    except AgentException as error:
        require(
            error.code
            == AgentErrorCode.RATE_LIMIT_EXCEEDED.value
        )

        require(error.status_code == 429)

    else:
        raise RuntimeError(
            "Exhausted call budget was not rejected."
        )

    require(exhausted_budget.used_calls == 1)

    print("[PASS] Test 8: Exhausted call budget rejection")

    # Test 9: Invalid input rejection
    # No additional provider invocation expected.

    validation_budget = client.create_call_budget()

    try:
        await client.invoke_structured(
            [],
            budget=validation_budget,
        )

    except AgentException as error:
        require(
            error.code
            == AgentErrorCode.INVALID_REQUEST.value
        )

        require(error.status_code == 422)

    else:
        raise RuntimeError(
            "Invalid input was not rejected."
        )

    require(validation_budget.used_calls == 0)

    print("[PASS] Test 9: Invalid input rejection")

    print("\n" + "=" * 60)
    print("ALL 9 CLIENT VERIFICATION CHECKS PASSED")
    print("=" * 60)


def main() -> int:
    try:
        asyncio.run(run_verification())

    except AgentException as error:
        print("\n[FAIL] Agent execution failed.")
        print(f"Error code: {error.code}")
        print(f"HTTP status: {error.status_code}")

        return 1

    except Exception as error:
        print("\n[FAIL] Verification failed.")
        print(f"Error type: {type(error).__name__}")

        return 1

    inspect_provider_retry_configuration()

    return 0


if __name__ == "__main__":
    raise SystemExit(main())