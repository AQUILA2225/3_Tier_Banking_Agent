"""Local prompt token estimation for agent prompt construction."""

from functools import lru_cache

import tiktoken
from langchain_core.messages import BaseMessage, get_buffer_string


_ENCODING_NAME = "cl100k_base"


@lru_cache(maxsize=1)
def _get_encoding() -> tiktoken.Encoding:
    """Load and reuse the local tokenizer."""
    return tiktoken.get_encoding(_ENCODING_NAME)


def count_prompt_tokens(messages: tuple[BaseMessage, ...]) -> int:
    """Estimate prompt tokens locally without calling an external API.

    This uses the cl100k_base tokenizer. Its output is an estimate,
    not an exact Gemini token count.
    """
    if (
        not isinstance(messages, tuple)
        or any(not isinstance(message, BaseMessage) for message in messages)
    ):
        raise ValueError("Invalid prompt messages.")

    if not messages:
        return 0

    prompt_text = get_buffer_string(list(messages))

    return len(
        _get_encoding().encode(
            prompt_text,
            disallowed_special=(),
        )
    )