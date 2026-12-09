from langchain_google_genai import ChatGoogleGenerativeAI

from app.core.config import Settings, get_settings
from app.schemas.agent_error import AgentErrorCode, AgentException


def create_gemini_client(
    config: Settings | None = None,
) -> ChatGoogleGenerativeAI:
    """Initialize a Gemini client without invoking the model."""

    if config is None:
        config = get_settings()

    try:
        api_key = config.require_google_api_key()
    except ValueError:
        raise AgentException(
            AgentErrorCode.LLM_UNAVAILABLE
        ) from None

    try:
        client = ChatGoogleGenerativeAI(
            model=config.gemini_model,
            google_api_key=api_key,
            vertexai=False,
            temperature=config.gemini_temperature,
            timeout=config.gemini_timeout_seconds,
            max_retries=0,
        )
    except Exception:
        raise AgentException(
            AgentErrorCode.LLM_UNAVAILABLE
        ) from None

    return client