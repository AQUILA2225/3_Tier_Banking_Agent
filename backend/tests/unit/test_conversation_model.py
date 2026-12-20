"""Metadata and ORM contract tests; the PostgreSQL migration is step 9.8.4.

No tables are created or database connection opened by this suite.
Real rejection of invalid rows is verified after the migration.
"""
from uuid import uuid4

import pytest
from sqlalchemy import BigInteger, CheckConstraint, DateTime, Integer, String, Uuid, inspect
from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import CreateTable

from app.db.base import Base
from app.models import User
from app.models.conversation import Conversation, ConversationStatus
from app.schemas.agent_conversation import (
    ConversationResponse, ConversationStatus as ResponseStatus,
)

pytestmark = pytest.mark.unit


def test_metadata_registration_and_columns():
    table = Conversation.__table__
    assert table.name == "conversations"
    assert Base.metadata.tables["conversations"] is table
    assert set(table.columns.keys()) == {
        "id", "user_id", "status", "created_at", "updated_at",
        "last_sequence", "active_request_id", "claim_expires_at", "claim_generation",
    }
    assert list(table.primary_key.columns.keys()) == ["id"]


def test_lifecycle_enum_matches_existing_schema():
    assert [item.value for item in ConversationStatus] == [
        item.value for item in ResponseStatus
    ] == ["ACTIVE", "CLOSED"]


@pytest.mark.parametrize("field,nullable", [
    ("id", False), ("user_id", False), ("active_request_id", True),
])
def test_uuid_columns(field, nullable):
    column = Conversation.__table__.c[field]
    assert isinstance(column.type, Uuid)
    assert column.type.as_uuid is True
    assert column.nullable is nullable


def test_primary_key_default_and_owner_foreign_key():
    table = Conversation.__table__
    assert table.c.id.default.is_callable
    assert table.c.id.default.arg(None).int != 0
    owner_fk, = table.c.user_id.foreign_keys
    assert owner_fk.target_fullname == "users.id"
    assert owner_fk.ondelete == "RESTRICT"
    assert owner_fk.column is User.__table__.c.id
    assert not table.c.active_request_id.foreign_keys


@pytest.mark.parametrize("field,nullable", [
    ("created_at", False), ("updated_at", False), ("claim_expires_at", True),
])
def test_timezone_aware_columns(field, nullable):
    column = Conversation.__table__.c[field]
    assert isinstance(column.type, DateTime)
    assert column.type.timezone is True
    assert column.nullable is nullable


def test_timestamp_activity_explicitly_managed():
    table = Conversation.__table__
    for field in ("created_at", "updated_at"):
        assert str(table.c[field].server_default.arg).lower() == "now()"
    assert table.c.updated_at.onupdate is None
    assert table.c.updated_at.server_onupdate is None
    assert table.c.claim_expires_at.server_default is None


def test_lifecycle_and_counter_defaults():
    table = Conversation.__table__
    assert isinstance(table.c.status.type, String)
    assert table.c.status.nullable is False
    assert table.c.status.default.arg == "ACTIVE"
    assert table.c.status.server_default.arg == "ACTIVE"
    assert isinstance(table.c.last_sequence.type, Integer)
    assert isinstance(table.c.claim_generation.type, BigInteger)
    for field in ("last_sequence", "claim_generation"):
        column = table.c[field]
        assert column.nullable is False
        assert column.default.arg == 0
        assert str(column.server_default.arg) == "0"
    assert table.c.active_request_id.default is None
    assert table.c.active_request_id.server_default is None


def test_named_check_constraints():
    checks = {
        str(item.sqltext): item.name
        for item in Conversation.__table__.constraints
        if isinstance(item, CheckConstraint)
    }
    expected = {
        "id <> '00000000-0000-0000-0000-000000000000'::uuid": "nonzero_id",
        "user_id <> '00000000-0000-0000-0000-000000000000'::uuid": "nonzero_user_id",
        "status IN ('ACTIVE', 'CLOSED')": "valid_status",
        "updated_at >= created_at": "valid_timestamps",
        "last_sequence BETWEEN 0 AND 2147483647": "valid_last_sequence",
        "claim_generation >= 0": "valid_claim_generation",
        "(active_request_id IS NULL AND claim_expires_at IS NULL) OR "
        "(active_request_id IS NOT NULL AND claim_expires_at IS NOT NULL)": "consistent_claim",
        "active_request_id IS NULL OR "
        "active_request_id <> '00000000-0000-0000-0000-000000000000'::uuid": "nonzero_active_request",
        "active_request_id IS NULL OR claim_generation > 0": "active_claim_generation",
        "status <> 'CLOSED' OR active_request_id IS NULL": "closed_without_claim",
    }
    assert set(expected) <= set(checks)
    for expression, name in expected.items():
        # Respect the project Base's constraint naming convention.
        assert str(checks[expression]).endswith(name)


def test_owner_and_retention_indexes():
    indexes = {
        idx.name: tuple(column.name for column in idx.columns)
        for idx in Conversation.__table__.indexes
    }
    assert indexes["ix_conversations_user_updated_id"] == ("user_id", "updated_at", "id")
    assert indexes["ix_conversations_updated_at"] == ("updated_at",)


def test_postgresql_ddl_compiles_without_database():
    ddl = str(CreateTable(Conversation.__table__).compile(dialect=postgresql.dialect()))
    assert "CREATE TABLE conversations" in ddl
    assert "REFERENCES users (id) ON DELETE RESTRICT" in ddl
    assert "TIMESTAMP WITH TIME ZONE" in ddl
    assert "BIGINT" in ddl
    assert "CHECK" in ddl


def test_owner_relationship_and_restrictive_delete_behavior():
    relationship = inspect(Conversation).relationships["user"]
    assert relationship.mapper.class_ is User
    assert relationship.uselist is False
    assert relationship.back_populates == "conversations"
    reverse = inspect(User).relationships["conversations"]
    assert reverse.mapper.class_ is Conversation
    assert reverse.uselist is True
    assert reverse.passive_deletes == "all"
    assert "delete" not in reverse.cascade
    assert "delete-orphan" not in reverse.cascade


def test_model_instance_does_not_require_database():
    owner_id = uuid4()
    conversation = Conversation(
        id=uuid4(), user_id=owner_id, status=ConversationStatus.ACTIVE.value,
        last_sequence=0, claim_generation=0,
    )
    assert conversation.user_id == owner_id
    assert conversation.status == "ACTIVE"
    assert conversation.active_request_id is None
    assert conversation.claim_expires_at is None


def test_internal_claim_fields_not_in_public_response():
    assert set(ConversationResponse.model_fields) == {
        "conversation_id", "status", "created_at", "updated_at",
    }
    assert "user_id" not in ConversationResponse.model_fields
    assert not {
        "last_sequence", "active_request_id", "claim_expires_at", "claim_generation",
    }.intersection(ConversationResponse.model_fields)
