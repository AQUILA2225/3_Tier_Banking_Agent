"""Verify contracts already implemented before conversation persistence.

These tests do not claim to test future repositories, DB ownership or leases.
No live provider, database connection or running API server is needed.
"""
from datetime import datetime, timezone
from inspect import Parameter, signature
from uuid import uuid4

import pytest
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from pydantic import ValidationError

from app.agents.prompts.prompt_builder import (
    DEFAULT_HISTORY_LIMIT, DEFAULT_PROMPT_TOKEN_LIMIT, MAX_PROMPT_BYTES,
    PromptBuilder,
)
from app.agents.prompts.system_prompt import get_system_prompt
from app.agents.tools.tool_authorization import ToolAuthorization
from app.core.config import Settings
from app.guardrails.config import DEFAULT_GUARDRAIL_CONFIG
from app.models import User, UserRole
from app.schemas.agent_conversation import (
    ConversationHistoryResponse,
    ConversationMessageResponse,
    ConversationResponse,
    ConversationStatus,
    MessageRole,
)
from app.schemas.agent_error import AgentException

pytestmark = pytest.mark.unit


@pytest.fixture
def ids():
    return {"conversation_id": uuid4(), "request_id": uuid4()}


def message(ids, **changes):
    fields = {
        "message_id": uuid4(),
        "conversation_id": ids["conversation_id"],
        "request_id": uuid4(),
        "role": MessageRole.USER,
        "content": "Show my balance",
        "sequence_number": 1,
        "created_at": datetime.now(timezone.utc),
    }
    return ConversationMessageResponse(**(fields | changes))


def test_persistable_roles_and_lifecycle_contract():
    assert {role.value for role in MessageRole} == {"USER", "ASSISTANT"}
    assert {status.value for status in ConversationStatus} == {"ACTIVE", "CLOSED"}


@pytest.mark.parametrize("schema,fields", [
    (ConversationResponse, {"conversation_id", "status", "created_at", "updated_at"}),
    (ConversationMessageResponse, {"message_id", "conversation_id", "request_id",
        "role", "content", "sequence_number", "created_at"}),
])
def test_public_schemas_do_not_carry_trusted_owner_or_execution_claim(schema, fields):
    assert set(schema.model_fields) == fields
    assert schema.model_config["frozen"] is True
    assert schema.model_config["extra"] == "forbid"
    assert schema.model_config["revalidate_instances"] == "always"


def test_existing_config_and_prompt_limits_agree():
    assert Settings.model_fields["agent_history_limit"].default == DEFAULT_HISTORY_LIMIT == 10
    assert Settings.model_fields["agent_retention_days"].default == 30
    assert DEFAULT_PROMPT_TOKEN_LIMIT == 8192
    assert MAX_PROMPT_BYTES == 32768
    assert DEFAULT_GUARDRAIL_CONFIG.max_input_length == 2000
    assert DEFAULT_GUARDRAIL_CONFIG.max_output_length == 4000


def test_prompt_builder_requires_trusted_keyword_arguments():
    params = signature(PromptBuilder.build_messages).parameters
    assert set(params) == {"self", "message", "conversation_id", "request_id", "history", "tool_results"}
    assert all(params[key].kind is Parameter.KEYWORD_ONLY for key in params if key != "self")
    assert all(params[key].default is Parameter.empty for key in ("message", "conversation_id", "request_id"))
    assert params["history"].default == ()
    assert params["tool_results"].default == ()


def test_history_schema_to_prompt_contract(ids):
    previous_request = uuid4()
    first = message(ids, request_id=previous_request)
    second = message(ids, request_id=previous_request, sequence_number=2,
                     role=MessageRole.ASSISTANT, content="Please select an account.")
    page = ConversationHistoryResponse(
        conversation_id=ids["conversation_id"], items=(first, second),
        limit=10, offset=0, has_more=False,
    )
    observed = []
    def count(messages):
        observed.append(messages)
        return 100
    result = PromptBuilder(count_tokens=count).build_messages(
        message="Show my balance", history=page.items, **ids,
    )
    assert [type(item) for item in result] == [SystemMessage, HumanMessage, AIMessage, HumanMessage]
    assert result[0].content == get_system_prompt()
    assert result[1].content == first.content
    assert result[2].content == second.content
    assert result[3].content == "Show my balance"
    assert observed == [tuple(result)]
    for item in result:
        assert str(previous_request) not in item.content
        assert str(ids["conversation_id"]) not in item.content
        assert str(ids["request_id"]) not in item.content


@pytest.mark.parametrize("kind", ["foreign", "current", "duplicate", "unordered", "forged_role"])
def test_prompt_rejects_untrusted_history_contract(ids, kind):
    first = message(ids)
    if kind == "foreign":
        history = (message(ids, conversation_id=uuid4()),)
    elif kind == "current":
        history = (message(ids, request_id=ids["request_id"]),)
    elif kind == "duplicate":
        history = (first, first)
    elif kind == "unordered":
        history = (message(ids, sequence_number=2), first)
    else:
        history = (first.model_copy(update={"role": "SYSTEM"}),)
    with pytest.raises(AgentException):
        PromptBuilder(count_tokens=lambda _: 100).build_messages(
            message="Show my balance", history=history, **ids,
        )


@pytest.mark.parametrize("role", ["SYSTEM", "TOOL"])
def test_message_storage_contract_rejects_privileged_role(ids, role):
    with pytest.raises(ValidationError):
        message(ids, role=role)


def test_assistant_history_input_size_boundary(ids):
    # The current schema allows longer assistant output than the prompt
    # builder allows in historical context. Do not weaken the builder.
    stored = message(ids, role=MessageRole.ASSISTANT, content="x" * 2001)
    assert len(stored.content) == 2001
    with pytest.raises(AgentException):
        PromptBuilder(count_tokens=lambda _: 100).build_messages(
            message="Show my balance", history=(stored,), **ids,
        )


def test_history_limit_rejects_overflow(ids):
    items = tuple(message(ids, sequence_number=i) for i in range(1, 12))
    with pytest.raises(AgentException):
        PromptBuilder(count_tokens=lambda _: 100).build_messages(
            message="Show my balance", history=items, **ids,
        )


def test_whole_prompt_token_budget_rejects_overflow(ids):
    with pytest.raises(AgentException):
        PromptBuilder(count_tokens=lambda _: DEFAULT_PROMPT_TOKEN_LIMIT + 1).build_messages(
            message="Show my balance", **ids,
        )


def test_conversation_owner_must_match_authenticated_customer(ids):
    user = User(
        id=uuid4(), full_name="Synthetic Customer",
        email="conversation-contract@example.com", password_hash="test-only-hash",
        role=UserRole.CUSTOMER.value, is_active=True,
    )
    with pytest.raises(AgentException):
        ToolAuthorization(authenticated_user=user, conversation_owner_id=uuid4(),
                        conversation_id=ids["conversation_id"], request_id=str(ids["request_id"]))
    authority = ToolAuthorization(
        authenticated_user=user, conversation_owner_id=user.id,
        conversation_id=ids["conversation_id"], request_id=str(ids["request_id"]),
    )
    assert authority.context.user_id == user.id
    assert authority.context.conversation_id == ids["conversation_id"]
    assert authority.context.request_id == ids["request_id"]
