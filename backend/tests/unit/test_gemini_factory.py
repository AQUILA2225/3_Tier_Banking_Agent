from unittest.mock import patch

import pytest

from app.agents.llm.factory import create_gemini_client
from app.core.config import Settings
from app.schemas.agent_error import AgentErrorCode, AgentException


pytestmark = pytest.mark.unit


FACTORY_PATH = "app.agents.llm.factory"


@pytest.fixture
def config(monkeypatch):
    for name in Settings.model_fields:
        monkeypatch.delenv(name.upper(), raising=False)
        monkeypatch.delenv(name.lower(), raising=False)

    return Settings(
        _env_file=None,
        db_password="synthetic",
        jwt_secret_key="a" * 64,
        google_api_key="synthetic-api-key",
    )


def test_client_initialization(config):
    with patch(
        f"{FACTORY_PATH}.ChatGoogleGenerativeAI"
    ) as constructor:

        client = create_gemini_client(config)

        assert client is constructor.return_value

        constructor.assert_called_once_with(
            model=config.gemini_model,
            google_api_key=config.google_api_key,
            vertexai=False,
            temperature=config.gemini_temperature,
            timeout=config.gemini_timeout_seconds,
            max_retries=0,
        )


def test_default_settings_used(config):
    with (
        patch(
            f"{FACTORY_PATH}.get_settings",
            return_value=config,
        ) as settings_provider,
        patch(
            f"{FACTORY_PATH}.ChatGoogleGenerativeAI"
        ) as constructor,
    ):
        client = create_gemini_client()

        settings_provider.assert_called_once_with()
        constructor.assert_called_once()

        assert client is constructor.return_value


def test_explicit_settings_used(config):
    with (
        patch(f"{FACTORY_PATH}.get_settings") as provider,
        patch(f"{FACTORY_PATH}.ChatGoogleGenerativeAI"),
    ):
        create_gemini_client(config)

        provider.assert_not_called()


def test_missing_api_key(config):
    config = config.model_copy(
        update={"google_api_key": None}
    )

    with patch(
        f"{FACTORY_PATH}.ChatGoogleGenerativeAI"
    ) as constructor:

        with pytest.raises(AgentException) as error:
            create_gemini_client(config)

        assert (
            error.value.code
            == AgentErrorCode.LLM_UNAVAILABLE.value
        )
        assert error.value.status_code == 503

        constructor.assert_not_called()


def test_custom_configuration(config):
    config = config.model_copy(
        update={
            "gemini_model": "gemini-3.7-flash",
            "gemini_timeout_seconds": 30,
            "gemini_temperature": 0.5,
        }
    )

    with patch(
        f"{FACTORY_PATH}.ChatGoogleGenerativeAI"
    ) as constructor:

        create_gemini_client(config)

        kwargs = constructor.call_args.kwargs

        assert kwargs["model"] == "gemini-3.7-flash"
        assert kwargs["timeout"] == 30
        assert kwargs["temperature"] == 0.5


def test_automatic_retries_disabled(config):
    with patch(
        f"{FACTORY_PATH}.ChatGoogleGenerativeAI"
    ) as constructor:

        create_gemini_client(config)

        assert constructor.call_args.kwargs["max_retries"] == 0


@pytest.mark.parametrize(
    "failure",
    [
        ValueError("synthetic-secret"),
        RuntimeError("synthetic-secret"),
        TypeError("synthetic-secret"),
        ConnectionError("synthetic-secret"),
    ],
)
def test_initialization_failure_is_sanitized(config, failure):
    with patch(
        f"{FACTORY_PATH}.ChatGoogleGenerativeAI",
        side_effect=failure,
    ):
        with pytest.raises(AgentException) as error:
            create_gemini_client(config)

        assert (
            error.value.code
            == AgentErrorCode.LLM_UNAVAILABLE.value
        )
        assert error.value.status_code == 503
        assert "synthetic-secret" not in str(error.value)
        assert error.value.__suppress_context__ is True


def test_initialization_does_not_invoke_model(config):
    with patch(
        f"{FACTORY_PATH}.ChatGoogleGenerativeAI"
    ) as constructor:

        client = create_gemini_client(config)

        client.invoke.assert_not_called()
        client.ainvoke.assert_not_called()


def test_api_key_remains_secret(config):
    with patch(
        f"{FACTORY_PATH}.ChatGoogleGenerativeAI"
    ) as constructor:

        create_gemini_client(config)

        key = constructor.call_args.kwargs["google_api_key"]

        assert key.get_secret_value() == "synthetic-api-key"
        assert "synthetic-api-key" not in str(key)
        assert "synthetic-api-key" not in repr(key)