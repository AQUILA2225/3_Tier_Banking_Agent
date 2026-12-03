import re
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class GuardrailConfig:

    policy_version: str = "1.0.0"

    max_input_length: int = 2000
    max_output_length: int = 4000
    max_tool_argument_bytes: int = 8192
    max_tool_calls: int = 5
    confirmation_ttl_seconds: int = 300
    max_reasks: int = 0

    def __post_init__(self) -> None:
        self._validate_policy_version()

        self._validate_integer(
            "max_input_length",
            self.max_input_length,
            1,
            10000,
        )

        self._validate_integer(
            "max_output_length",
            self.max_output_length,
            1,
            20000,
        )

        self._validate_integer(
            "max_tool_argument_bytes",
            self.max_tool_argument_bytes,
            1,
            65536,
        )

        self._validate_integer(
            "max_tool_calls",
            self.max_tool_calls,
            1,
            20,
        )

        self._validate_integer(
            "confirmation_ttl_seconds",
            self.confirmation_ttl_seconds,
            30,
            900,
        )

        self._validate_integer(
            "max_reasks",
            self.max_reasks,
            0,
            0,
        )

    def _validate_policy_version(self) -> None:
        if type(self.policy_version) is not str:
            raise TypeError("policy_version must be a string.")

        if not 5 <= len(self.policy_version) <= 20:
            raise ValueError("Invalid policy version length.")

        pattern = r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)"

        if re.fullmatch(pattern, self.policy_version) is None:
            raise ValueError(
                "policy_version must use semantic version format."
            )

    @staticmethod
    def _validate_integer(
        name: str,
        value: int,
        minimum: int,
        maximum: int,
    ) -> None:

        if type(value) is not int:
            raise TypeError(f"{name} must be an integer.")

        if not minimum <= value <= maximum:
            raise ValueError(
                f"{name} must be between {minimum} and {maximum}."
            )


DEFAULT_GUARDRAIL_CONFIG = GuardrailConfig()