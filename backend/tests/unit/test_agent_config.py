import pytest
from pydantic import SecretStr, ValidationError

from app.core.config import Settings
from app.guardrails.config import DEFAULT_GUARDRAIL_CONFIG

pytestmark = pytest.mark.unit


@pytest.fixture
def make_settings(monkeypatch):
    for name in Settings.model_fields:
        monkeypatch.delenv(name.upper(), raising=False)
        monkeypatch.delenv(name.lower(), raising=False)

    def factory(**kwargs):
        return Settings(_env_file=None, db_password="synthetic", jwt_secret_key="a" * 64, **kwargs)

    return factory


def test_agent_defaults(make_settings):
    settings = make_settings()
    assert settings.gemini_model == "gemini-3.6-flash"
    assert settings.gemini_timeout_seconds == 60
    assert settings.gemini_max_retries == 1
    assert settings.agent_deadline_seconds == 90
    assert settings.agent_max_llm_calls == 6
    assert settings.agent_history_limit == 10
    assert settings.agent_retention_days == 30
    assert settings.gemini_temperature == 0.0


@pytest.mark.parametrize("key", [None, ""])
def test_missing_key(make_settings, key):
    settings = make_settings(google_api_key=key)
    assert settings.google_api_key is None
    with pytest.raises(ValueError, match="not configured"):
        settings.require_google_api_key()


def test_secret_key(make_settings):
    settings = make_settings(google_api_key="synthetic-test-key")
    assert isinstance(settings.require_google_api_key(), SecretStr)
    assert settings.require_google_api_key().get_secret_value() == "synthetic-test-key"
    assert "synthetic-test-key" not in repr(settings)


@pytest.mark.parametrize("key", [" ", "abc def", "abc\n", "abc\x00"])
def test_invalid_key(make_settings, key):
    with pytest.raises(ValidationError):
        make_settings(google_api_key=key)


@pytest.mark.parametrize("field,value", [
    ("gemini_model", ""), ("gemini_model", "models/gemini-3.6-flash"),
    ("gemini_temperature", -1), ("gemini_temperature", 3),
    ("gemini_temperature", float("nan")),
    ("gemini_timeout_seconds", 0), ("gemini_timeout_seconds", 121),
    ("gemini_max_retries", -1), ("gemini_max_retries", 2),
    ("agent_deadline_seconds", 0), ("agent_deadline_seconds", 181),
    ("agent_max_llm_calls", 0), ("agent_max_llm_calls", 7),
    ("agent_history_limit", 0), ("agent_history_limit", 11),
    ("agent_retention_days", 0), ("agent_retention_days", 31),
])
def test_invalid_limits(make_settings, field, value):
    with pytest.raises(ValidationError):
        make_settings(**{field: value})


def test_timeout_exceeds_deadline(make_settings):
    with pytest.raises(ValidationError, match="cannot exceed"):
        make_settings(gemini_timeout_seconds=60, agent_deadline_seconds=59)


def test_guardrail_limits(make_settings):
    settings = make_settings()
    assert settings.agent_max_tool_calls == DEFAULT_GUARDRAIL_CONFIG.max_tool_calls
    assert settings.agent_max_input_length == DEFAULT_GUARDRAIL_CONFIG.max_input_length
    assert settings.agent_max_output_length == DEFAULT_GUARDRAIL_CONFIG.max_output_length


def test_environment_loading(make_settings, monkeypatch):
    monkeypatch.setenv("GEMINI_TIMEOUT_SECONDS", "45")
    monkeypatch.setenv("GOOGLE_API_KEY", "synthetic-env-key")
    settings = make_settings()
    assert settings.gemini_timeout_seconds == 45
    assert settings.require_google_api_key().get_secret_value() == "synthetic-env-key"
