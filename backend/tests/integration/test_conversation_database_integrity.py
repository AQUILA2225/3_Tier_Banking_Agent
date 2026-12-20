"""Real PostgreSQL integrity checks for the two migrated conversation tables.

The existing test_engine fixture upgrades the isolated test database to the
current Alembic head. db_session isolates each test with a rollback. No
production connection, DDL mutation, table truncation, or live LLM call occurs.
"""
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from sqlalchemy import CheckConstraint, UniqueConstraint, delete, insert, inspect, select, text
from sqlalchemy.exc import IntegrityError

from app.db.base import Base
from app.models import (
    Account, AccountStatus, AccountType, AuditLog, User, UserRole,
    Conversation, ConversationStatus, ConversationMessage, MessageRole,
)

pytestmark = pytest.mark.integration
ZERO = UUID(int=0)
NOW = datetime(2026, 12, 20, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def isolated_database(db_session):
    identity = tuple(db_session.execute(
        text("SELECT current_database(), current_user")
    ).one())
    assert identity == ("banking_agent_test_db", "banking_test_app")


@pytest.fixture
def owner(db_session):
    user = User(
        full_name="Conversation Test Customer",
        email=f"{uuid4().hex}@example.com",
        password_hash="test-only-password-hash",
        role=UserRole.CUSTOMER.value,
        is_active=True,
    )
    db_session.add(user)
    db_session.flush()
    return user


@pytest.fixture
def conversation(db_session, owner):
    item = Conversation(user_id=owner.id)
    db_session.add(item)
    db_session.flush()
    return item


def insert_conversation(db, user_id, **overrides):
    data = {"id": uuid4(), "user_id": user_id}
    data.update(overrides)
    db.execute(insert(Conversation.__table__).values(**data))
    return data["id"]


def insert_message(db, conversation_id, **overrides):
    data = {
        "id": uuid4(), "conversation_id": conversation_id,
        "role": MessageRole.USER.value, "content": "Show my balance",
        "sequence_number": 1, "request_id": uuid4(),
    }
    data.update(overrides)
    db.execute(insert(ConversationMessage.__table__).values(**data))
    return data["id"]


def reject(db, sqlstate, operation):
    # The SAVEPOINT makes a failed SQL statement safe within the
    # fixture's enclosing rollback-only transaction.
    with pytest.raises(IntegrityError) as error:
        with db.begin_nested():
            operation()
    assert error.value.orig.sqlstate == sqlstate
    assert db.execute(text("SELECT 1")).scalar_one() == 1


def test_migrated_metadata_and_exports(db_session):
    inspector = inspect(db_session.connection())
    assert {"conversations", "conversation_messages"} <= set(inspector.get_table_names())
    for model in (Conversation, ConversationMessage):
        table = model.__table__
        assert Base.metadata.tables[table.name] is table
        actual = {col["name"]: col for col in inspector.get_columns(table.name)}
        assert set(actual) == set(table.c.keys())
        assert inspector.get_pk_constraint(table.name)["constrained_columns"] == ["id"]
        for column in table.c:
            assert actual[column.name]["nullable"] == column.nullable
        checks = {row["name"] for row in inspector.get_check_constraints(table.name)}
        expected = {str(c.name) for c in table.constraints if isinstance(c, CheckConstraint)}
        assert expected <= checks
        unique = {tuple(row["column_names"]) for row in inspector.get_unique_constraints(table.name)}
        assert {tuple(c.columns.keys()) for c in table.constraints if isinstance(c, UniqueConstraint)} <= unique
        indexes = {row["name"]: tuple(row["column_names"])
                   for row in inspector.get_indexes(table.name)}
        for idx in table.indexes:
            assert indexes[idx.name] == tuple(col.name for col in idx.columns)


def test_migrated_foreign_key_actions(db_session):
    inspector = inspect(db_session.connection())
    for table, field, target, action in (
        ("conversations", "user_id", "users", "RESTRICT"),
        ("conversation_messages", "conversation_id", "conversations", "CASCADE"),
    ):
        fk, = [row for row in inspector.get_foreign_keys(table)
               if row["constrained_columns"] == [field]]
        assert fk["referred_table"] == target
        assert fk["referred_columns"] == ["id"]
        assert fk["options"].get("ondelete") == action


def test_server_defaults_and_claim_activity_timestamp(db_session, owner):
    cid = insert_conversation(db_session, owner.id)
    table = Conversation.__table__
    initial = db_session.execute(select(table).where(table.c.id == cid)).mappings().one()
    assert initial["status"] == ConversationStatus.ACTIVE.value
    assert initial["last_sequence"] == initial["claim_generation"] == 0
    assert initial["active_request_id"] is initial["claim_expires_at"] is None
    assert initial["created_at"].tzinfo is not None
    assert initial["updated_at"] == initial["created_at"]
    db_session.execute(table.update().where(table.c.id == cid).values(
        active_request_id=uuid4(), claim_expires_at=NOW + timedelta(seconds=90),
        claim_generation=1,
    ))
    after = db_session.execute(select(table).where(table.c.id == cid)).mappings().one()
    assert after["updated_at"] == initial["updated_at"]
    assert after["claim_generation"] == 1


@pytest.mark.parametrize("changes", [
    {"id": ZERO},
    {"user_id": ZERO},
    {"status": "UNKNOWN"},
    {"status": "ACTIVE", "created_at": NOW, "updated_at": NOW - timedelta(seconds=1)},
    {"last_sequence": -1},
    {"claim_generation": -1},
    {"active_request_id": uuid4(), "claim_generation": 1},
    {"claim_expires_at": NOW, "claim_generation": 1},
    {"active_request_id": ZERO, "claim_expires_at": NOW, "claim_generation": 1},
    {"active_request_id": uuid4(), "claim_expires_at": NOW, "claim_generation": 0},
    {"status": "CLOSED", "active_request_id": uuid4(),
     "claim_expires_at": NOW, "claim_generation": 1},
])
def test_conversation_check_constraints(db_session, owner, changes):
    # Zero user ID violates both CHECK and FK; PostgreSQL checks the row
    # CHECK first. Error details must never be included in application logs.
    values = {"id": uuid4(), "user_id": owner.id} | changes
    reject(db_session, "23514", lambda: db_session.execute(
        insert(Conversation.__table__).values(**values)
    ))


def test_conversation_unknown_owner_rejected(db_session):
    reject(db_session, "23503", lambda: insert_conversation(db_session, uuid4()))


def test_conversation_null_owner_rejected(db_session):
    reject(db_session, "23502", lambda: insert_conversation(db_session, None))


def test_delete_owner_restricted(db_session, owner, conversation):
    reject(db_session, "23503", lambda: db_session.execute(
        delete(User.__table__).where(User.__table__.c.id == owner.id)
    ))
    assert db_session.get(Conversation, conversation.id) is not None


def test_valid_closed_conversation(db_session, owner):
    cid = insert_conversation(db_session, owner.id, status="CLOSED")
    assert db_session.get(Conversation, cid).status == "CLOSED"


@pytest.mark.parametrize("changes", [
    {"id": ZERO},
    {"conversation_id": ZERO},
    {"request_id": ZERO},
    {"role": "SYSTEM"},
    {"role": "TOOL"},
    {"sequence_number": 0},
    {"sequence_number": -1},
    {"content": ""},
    {"content": " \t\n "},
    {"role": "USER", "content": "x" * 2001},
    {"role": "ASSISTANT", "content": "x" * 4001},
])
def test_message_check_constraints(db_session, conversation, changes):
    values = {
        "id": uuid4(), "conversation_id": conversation.id, "request_id": uuid4(),
        "role": "USER", "content": "Show my balance", "sequence_number": 1,
    } | changes
    reject(db_session, "23514", lambda: db_session.execute(
        insert(ConversationMessage.__table__).values(**values)
    ))


@pytest.mark.parametrize("field", ["conversation_id", "request_id", "role", "content", "sequence_number", "created_at"])
def test_message_required_fields(db_session, conversation, field):
    values = {
        "id": uuid4(), "conversation_id": conversation.id, "request_id": uuid4(),
        "role": "USER", "content": "Show my balance", "sequence_number": 1,
    }
    values[field] = None
    reject(db_session, "23502", lambda: db_session.execute(
        insert(ConversationMessage.__table__).values(**values)
    ))


def test_unknown_conversation_rejected(db_session):
    reject(db_session, "23503", lambda: insert_message(db_session, uuid4()))


def test_duplicate_message_sequence_rejected(db_session, conversation):
    insert_message(db_session, conversation.id)
    reject(db_session, "23505", lambda: insert_message(
        db_session, conversation.id, request_id=uuid4(), sequence_number=1,
    ))


def test_duplicate_request_role_rejected(db_session, conversation):
    request_id = uuid4()
    insert_message(db_session, conversation.id, request_id=request_id)
    reject(db_session, "23505", lambda: insert_message(
        db_session, conversation.id, request_id=request_id, sequence_number=2,
    ))


def test_valid_pair_role_lengths_and_ordering(db_session, conversation):
    request = uuid4()
    # Insert higher sequence first to prove ordering isn't insertion order.
    second_id = insert_message(
        db_session, conversation.id, role="ASSISTANT", content="x" * 4000,
        sequence_number=2, request_id=request,
    )
    first_id = insert_message(
        db_session, conversation.id, role="USER", content="x" * 2000,
        sequence_number=1, request_id=request,
    )
    db_session.expire(conversation, ["messages"])
    assert [m.id for m in conversation.messages] == [first_id, second_id]
    assert [len(m.content) for m in conversation.messages] == [2000, 4000]
    assert all(m.created_at.tzinfo is not None for m in conversation.messages)


def test_sequence_and_request_uniqueness_scoped_to_conversation(db_session, owner, conversation):
    other = insert_conversation(db_session, owner.id)
    request = uuid4()
    one = insert_message(db_session, conversation.id, request_id=request)
    two = insert_message(db_session, other, request_id=request)
    assert one != two
    assert db_session.get(ConversationMessage, one).sequence_number == 1
    assert db_session.get(ConversationMessage, two).sequence_number == 1


def test_conversation_delete_cascades_only_own_messages(db_session, owner, conversation):
    cid = conversation.id
    other = insert_conversation(db_session, owner.id)
    first = insert_message(db_session, cid, sequence_number=1)
    second = insert_message(db_session, cid, sequence_number=2, role="ASSISTANT")
    retained = insert_message(db_session, other)
    account = Account(
        user_id=owner.id, account_number=str(uuid4().int % (10 ** 20)).zfill(20),
        account_type=AccountType.SAVINGS.value, balance=Decimal("100000.00"),
        currency="INR", status=AccountStatus.ACTIVE.value,
    )
    audit = AuditLog(
        user_id=owner.id, request_id=uuid4(), action="CONVERSATION_TEST",
        entity_type="GUARDRAIL", event_details={"category": "SYNTHETIC_TEST"},
    )
    db_session.add_all([account, audit])
    db_session.flush()
    account_id, audit_id, user_id = account.id, audit.id, owner.id
    db_session.execute(delete(Conversation.__table__).where(Conversation.__table__.c.id == cid))
    # Core queries directly verify database state without stale identity-map objects.
    messages = ConversationMessage.__table__
    assert not db_session.scalars(select(messages.c.id).where(messages.c.id.in_([first, second]))).all()
    assert db_session.scalar(select(messages.c.id).where(messages.c.id == retained)) == retained
    assert db_session.scalar(select(Conversation.__table__.c.id).where(Conversation.__table__.c.id == other)) == other
    assert db_session.scalar(select(User.__table__.c.id).where(User.__table__.c.id == user_id)) == user_id
    assert db_session.scalar(select(Account.__table__.c.balance).where(Account.__table__.c.id == account_id)) == Decimal("100000.00")
    assert db_session.scalar(select(AuditLog.__table__.c.id).where(AuditLog.__table__.c.id == audit_id)) == audit_id
