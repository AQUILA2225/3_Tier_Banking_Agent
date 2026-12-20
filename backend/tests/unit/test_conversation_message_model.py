"""Conversation message metadata and ORM tests (no DB connection).

PostgreSQL constraint enforcement, deletion and transactional persistence
are verified after the combined migration and later service implementation.
"""
from uuid import uuid4

import pytest
from sqlalchemy import (
    CheckConstraint, DateTime, Integer, String, Text, UniqueConstraint,
    Uuid, inspect,
)
from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import CreateTable

from app.db.base import Base
from app.models.conversation import Conversation
from app.models.conversation_message import ConversationMessage, MessageRole
from app.schemas.agent_conversation import (
    ConversationMessageResponse, MessageRole as ResponseRole,
)

pytestmark = pytest.mark.unit


def test_metadata_and_column_contract():
    table = ConversationMessage.__table__
    assert table.name == "conversation_messages"
    assert Base.metadata.tables["conversation_messages"] is table
    assert set(table.columns.keys()) == {
        "id", "conversation_id", "role", "content",
        "sequence_number", "request_id", "created_at",
    }
    assert tuple(table.primary_key.columns.keys()) == ("id",)


def test_role_enum_matches_existing_schema():
    assert [role.value for role in MessageRole] == [
        role.value for role in ResponseRole
    ] == ["USER", "ASSISTANT"]


@pytest.mark.parametrize("name", ["id", "conversation_id", "request_id"])
def test_uuid_columns(name):
    column = ConversationMessage.__table__.c[name]
    assert isinstance(column.type, Uuid)
    assert column.type.as_uuid is True
    assert column.nullable is False


def test_uuid_default_and_conversation_foreign_key():
    table = ConversationMessage.__table__
    assert table.c.id.default.is_callable
    assert table.c.id.default.arg(None).int != 0
    parent, = table.c.conversation_id.foreign_keys
    assert parent.target_fullname == "conversations.id"
    assert parent.column is Conversation.__table__.c.id
    assert parent.ondelete == "CASCADE"
    assert not table.c.request_id.foreign_keys
    assert table.c.request_id.default is None


@pytest.mark.parametrize("name,column_type", [
    ("role", String), ("content", Text), ("sequence_number", Integer),
])
def test_required_payload_columns(name, column_type):
    column = ConversationMessage.__table__.c[name]
    assert isinstance(column.type, column_type)
    assert column.nullable is False
    assert column.default is None
    assert column.server_default is None


def test_created_at_is_timezone_aware_and_server_generated():
    column = ConversationMessage.__table__.c.created_at
    assert isinstance(column.type, DateTime)
    assert column.type.timezone is True
    assert column.nullable is False
    assert str(column.server_default.arg).lower() == "now()"
    assert column.onupdate is None


def test_named_check_constraints():
    checks = {
        str(item.sqltext): item.name
        for item in ConversationMessage.__table__.constraints
        if isinstance(item, CheckConstraint)
    }
    expected = {
        "id <> '00000000-0000-0000-0000-000000000000'::uuid": "nonzero_id",
        "conversation_id <> '00000000-0000-0000-0000-000000000000'::uuid": "nonzero_conversation_id",
        "request_id <> '00000000-0000-0000-0000-000000000000'::uuid": "nonzero_request_id",
        "role IN ('USER', 'ASSISTANT')": "valid_role",
        "sequence_number BETWEEN 1 AND 2147483647": "valid_sequence_number",
        "content ~ '[^[:space:]]'": "nonblank_content",
        "(role = 'USER' AND char_length(content) BETWEEN 1 AND 2000) OR "
        "(role = 'ASSISTANT' AND char_length(content) BETWEEN 1 AND 4000)": "valid_role_content_length",
    }
    assert set(expected) <= set(checks)
    for expression, name in expected.items():
        assert str(checks[expression]).endswith(name)


def test_sequence_and_request_role_uniqueness():
    keys = {
        tuple(item.columns.keys()): item.name
        for item in ConversationMessage.__table__.constraints
        if isinstance(item, UniqueConstraint)
    }
    assert keys[("conversation_id", "sequence_number")] == "uq_conversation_messages_sequence"
    assert keys[("conversation_id", "request_id", "role")] == "uq_conversation_messages_request_role"


def test_postgresql_ddl_compiles_without_database():
    ddl = str(CreateTable(ConversationMessage.__table__).compile(dialect=postgresql.dialect()))
    assert "CREATE TABLE conversation_messages" in ddl
    assert "REFERENCES conversations (id) ON DELETE CASCADE" in ddl
    assert "TIMESTAMP WITH TIME ZONE" in ddl
    assert "CHECK" in ddl
    assert "UNIQUE (conversation_id, sequence_number)" in ddl
    assert "UNIQUE (conversation_id, request_id, role)" in ddl


def test_bidirectional_relationship_and_deletion_boundary():
    child = inspect(ConversationMessage).relationships["conversation"]
    assert child.mapper.class_ is Conversation
    assert child.uselist is False
    assert child.back_populates == "messages"
    assert "delete" not in child.cascade
    reverse = inspect(Conversation).relationships["messages"]
    assert reverse.mapper.class_ is ConversationMessage
    assert reverse.uselist is True
    assert reverse.back_populates == "conversation"
    assert reverse.passive_deletes == "all"
    assert "delete" not in reverse.cascade
    assert "delete-orphan" not in reverse.cascade
    assert len(reverse.order_by) == 1
    assert reverse.order_by[0].name == "sequence_number"


def test_in_memory_message_pair_contract():
    cid, owner, request = uuid4(), uuid4(), uuid4()
    conversation = Conversation(
        id=cid, user_id=owner, status="ACTIVE",
        last_sequence=0, claim_generation=0,
    )
    first = ConversationMessage(
        id=uuid4(), conversation_id=cid, request_id=request,
        role=MessageRole.USER.value, content="Show my balance", sequence_number=1,
    )
    second = ConversationMessage(
        id=uuid4(), conversation_id=cid, request_id=request,
        role=MessageRole.ASSISTANT.value,
        content="Please select an account.", sequence_number=2,
    )
    first.conversation = conversation
    second.conversation = conversation
    assert conversation.messages == [first, second]
    assert first.conversation is second.conversation is conversation
    assert first.request_id == second.request_id
    # ORM construction doesn't provide service-layer turn atomicity or
    # allocate persisted sequence numbers.
    assert conversation.last_sequence == 0


def test_public_message_contract_excludes_internal_metadata():
    assert set(ConversationMessageResponse.model_fields) == {
        "message_id", "conversation_id", "request_id", "role",
        "content", "sequence_number", "created_at",
    }
    assert not {"user_id", "claim_generation", "active_request_id",
                "claim_expires_at", "last_sequence"}.intersection(
                    ConversationMessageResponse.model_fields
                )
