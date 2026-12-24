from datetime import datetime, timezone
from unittest.mock import Mock
from uuid import uuid4

import pytest
from langchain_core.messages import (
    AIMessage,
    HumanMessage,
    SystemMessage,
)

from app.agents.memory_adapter import LangChainMemoryAdapter
from app.agents.prompts.prompt_builder import PromptBudgetExceeded
from app.schemas.agent_conversation import (
    ConversationMessageResponse,
    MessageRole,
)
from app.schemas.agent_error import (
    AgentErrorCode,
    AgentException,
)


@pytest.fixture
def ids():
    return {
        "user_id": uuid4(),
        "conversation_id": uuid4(),
        "request_id": uuid4(),
    }


def make_history(ids, turns=1):
    messages = []

    for index in range(turns):
        request_id = uuid4()

        for offset, role, content in (
            (1, MessageRole.USER, "Show my accounts"),
            (
                2,
                MessageRole.ASSISTANT,
                "Your accounts are available.",
            ),
        ):
            messages.append(
                ConversationMessageResponse(
                    message_id=uuid4(),
                    conversation_id=ids["conversation_id"],
                    request_id=request_id,
                    role=role,
                    content=content,
                    sequence_number=index * 2 + offset,
                    created_at=datetime.now(timezone.utc),
                )
            )

    return tuple(messages)


def make_adapter(count_tokens=None, history_limit=10):
    if count_tokens is None:
        count_tokens = lambda _: 100

    return LangChainMemoryAdapter(
        Mock(),
        count_tokens=count_tokens,
        history_limit=history_limit,
    )


def build(adapter, ids, **kwargs):
    return adapter.build_messages(
        **ids,
        message="Show my balance",
        **kwargs,
    )


def test_empty_history(ids):
    adapter = make_adapter()
    adapter.history.load_history = Mock(return_value=())

    messages = build(adapter, ids)

    assert len(messages) == 2
    assert isinstance(messages[0], SystemMessage)
    assert isinstance(messages[1], HumanMessage)
    assert messages[-1].content == "Show my balance"


def test_complete_turn(ids):
    adapter = make_adapter()
    adapter.history.load_history = Mock(
        return_value=make_history(ids)
    )

    messages = build(adapter, ids)

    assert [type(item) for item in messages] == [
        SystemMessage,
        HumanMessage,
        AIMessage,
        HumanMessage,
    ]

    assert messages[1].content == "Show my accounts"
    assert messages[2].content == "Your accounts are available."


def test_authorized_history_arguments(ids):
    adapter = make_adapter()
    adapter.history.load_history = Mock(return_value=())

    build(adapter, ids)

    adapter.history.load_history.assert_called_once_with(
        **ids,
        message="Show my balance",
    )


def test_authorization_failure_stops_prompt(ids):
    adapter = make_adapter()

    adapter.history.load_history = Mock(
        side_effect=PermissionError("Denied")
    )

    adapter.builder.build_messages = Mock()

    with pytest.raises(PermissionError):
        build(adapter, ids)

    adapter.builder.build_messages.assert_not_called()


def test_history_failure_is_not_ignored(ids):
    adapter = make_adapter()

    adapter.history.load_history = Mock(
        side_effect=AgentException(
            AgentErrorCode.INVALID_REQUEST
        )
    )

    adapter.builder.build_messages = Mock()

    with pytest.raises(AgentException):
        build(adapter, ids)

    adapter.builder.build_messages.assert_not_called()


def test_oldest_turn_removed_on_budget_overflow(ids):
    adapter = make_adapter(
        count_tokens=lambda messages: len(messages) * 1500
    )

    adapter.history.load_history = Mock(
        return_value=make_history(ids, turns=3)
    )

    messages = build(adapter, ids)

    assert len(messages) == 4
    assert isinstance(messages[1], HumanMessage)
    assert isinstance(messages[2], AIMessage)


def test_all_history_removed_when_required(ids):
    adapter = make_adapter(
        count_tokens=lambda messages: len(messages) * 3000
    )

    adapter.history.load_history = Mock(
        return_value=make_history(ids)
    )

    messages = build(adapter, ids)

    assert len(messages) == 2


def test_base_prompt_overflow_fails(ids):
    adapter = make_adapter(
        count_tokens=lambda _: 8193
    )

    adapter.history.load_history = Mock(return_value=())

    with pytest.raises(PromptBudgetExceeded):
        build(adapter, ids)


def test_invalid_history_is_not_silently_removed(ids):
    adapter = make_adapter()

    history = make_history(ids)

    invalid_history = (
        history[0].model_copy(
            update={"conversation_id": uuid4()}
        ),
        history[1],
    )

    adapter.history.load_history = Mock(
        return_value=invalid_history
    )

    with pytest.raises(AgentException):
        build(adapter, ids)


def test_invalid_tool_results_rejected(ids):
    adapter = make_adapter()
    adapter.history.load_history = Mock(return_value=())

    with pytest.raises(AgentException):
        build(adapter, ids, tool_results=({},))


def test_backend_identifiers_not_in_prompt(ids):
    adapter = make_adapter()
    adapter.history.load_history = Mock(
        return_value=make_history(ids)
    )

    messages = build(adapter, ids)

    for message in messages:
        for identifier in ids.values():
            assert str(identifier) not in message.content


def test_fresh_messages_on_each_call(ids):
    adapter = make_adapter()
    adapter.history.load_history = Mock(return_value=())

    first = build(adapter, ids)
    first.clear()

    second = build(adapter, ids)

    assert len(second) == 2


def test_no_history_leak_between_requests(ids):
    adapter = make_adapter()

    adapter.history.load_history = Mock(
        side_effect=[make_history(ids), ()]
    )

    first = build(adapter, ids)

    other_ids = {
        "user_id": uuid4(),
        "conversation_id": uuid4(),
        "request_id": uuid4(),
    }

    second = build(adapter, other_ids)

    assert len(first) == 4
    assert len(second) == 2