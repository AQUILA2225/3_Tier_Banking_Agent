"""Tests for local prompt token estimation."""

import pytest
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage

from app.agents.llm.token_counter import count_prompt_tokens


def test_count_prompt_tokens_returns_positive_integer():
    messages = (
        SystemMessage(content="You are a banking assistant."),
        HumanMessage(content="Show my account balance."),
    )

    result = count_prompt_tokens(messages)

    assert type(result) is int
    assert result > 0


def test_count_prompt_tokens_returns_zero_for_empty_tuple():
    assert count_prompt_tokens(()) == 0


def test_count_prompt_tokens_handles_special_token_text():
    messages = (
        HumanMessage(content="Explain the text <|endoftext|> safely."),
    )

    result = count_prompt_tokens(messages)

    assert type(result) is int
    assert result > 0


def test_count_prompt_tokens_accepts_ai_messages():
    messages = (
        AIMessage(content="Your account balance is available."),
    )

    assert count_prompt_tokens(messages) > 0


@pytest.mark.parametrize(
    "messages",
    [
        [],
        "invalid",
        (object(),),
        (None,),
    ],
)
def test_count_prompt_tokens_rejects_invalid_messages(messages):
    with pytest.raises(ValueError):
        count_prompt_tokens(messages)