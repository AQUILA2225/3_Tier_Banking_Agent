from dataclasses import FrozenInstanceError, replace

import pytest

from app.guardrails.config import (
    DEFAULT_GUARDRAIL_CONFIG,
    GuardrailConfig,
)


pytestmark = pytest.mark.unit


def test_default_configuration():

    config = DEFAULT_GUARDRAIL_CONFIG

    assert config.policy_version == "1.0.0"
    assert config.max_input_length == 2000
    assert config.max_output_length == 4000
    assert config.max_tool_argument_bytes == 8192
    assert config.max_tool_calls == 5
    assert config.confirmation_ttl_seconds == 300
    assert config.max_reasks == 0


def test_configuration_is_immutable():

    config = GuardrailConfig()

    with pytest.raises(FrozenInstanceError):
        config.max_input_length = 5000


def test_custom_valid_configuration():

    config = GuardrailConfig(
        policy_version="2.1.0",
        max_input_length=3000,
        max_output_length=6000,
        max_tool_argument_bytes=16384,
        max_tool_calls=10,
        confirmation_ttl_seconds=600,
    )

    assert config.policy_version == "2.1.0"
    assert config.max_input_length == 3000
    assert config.max_output_length == 6000
    assert config.max_tool_argument_bytes == 16384
    assert config.max_tool_calls == 10
    assert config.confirmation_ttl_seconds == 600


@pytest.mark.parametrize(
    "value",
    [
        "",
        "1",
        "1.0",
        "v1.0.0",
        "01.0.0",
        "1.00.0",
        "1.0.00",
        "-1.0.0",
        "1.0.0-beta",
        "1.0.0 ",
        "12345678901234567890.0.0",
    ],
)
def test_invalid_policy_version(value):

    with pytest.raises(ValueError):
        GuardrailConfig(policy_version=value)


@pytest.mark.parametrize(
    "value",
    [None, 1, True, 1.0, []],
)
def test_invalid_policy_version_type(value):

    with pytest.raises(TypeError):
        GuardrailConfig(policy_version=value)


LIMITS = [
    ("max_input_length", 1, 10000),
    ("max_output_length", 1, 20000),
    ("max_tool_argument_bytes", 1, 65536),
    ("max_tool_calls", 1, 20),
    ("confirmation_ttl_seconds", 30, 900),
    ("max_reasks", 0, 0),
]


@pytest.mark.parametrize(
    "field,minimum,maximum",
    LIMITS,
)
def test_valid_boundary_values(field, minimum, maximum):

    lower = replace(
        DEFAULT_GUARDRAIL_CONFIG,
        **{field: minimum},
    )

    upper = replace(
        DEFAULT_GUARDRAIL_CONFIG,
        **{field: maximum},
    )

    assert getattr(lower, field) == minimum
    assert getattr(upper, field) == maximum


@pytest.mark.parametrize(
    "field,minimum,maximum",
    LIMITS,
)
def test_invalid_boundary_values(field, minimum, maximum):

    with pytest.raises(ValueError):
        replace(
            DEFAULT_GUARDRAIL_CONFIG,
            **{field: minimum - 1},
        )

    with pytest.raises(ValueError):
        replace(
            DEFAULT_GUARDRAIL_CONFIG,
            **{field: maximum + 1},
        )


@pytest.mark.parametrize(
    "field",
    [item[0] for item in LIMITS],
)
@pytest.mark.parametrize(
    "value",
    [True, False, 1.0, "1", None],
)
def test_invalid_integer_types(field, value):

    with pytest.raises(TypeError):
        replace(
            DEFAULT_GUARDRAIL_CONFIG,
            **{field: value},
        )