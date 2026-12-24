"""PostgreSQL repository tests using the existing isolated db_session."""
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from sqlalchemy import select, text

from app.models import User, UserRole
from app.models.conversation import Conversation
from app.models.conversation_message import ConversationMessage
from app.repositories.conversation_repository import ConversationRepository

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def isolated_database(db_session):
    assert tuple(db_session.execute(text(
        "SELECT current_database(), current_user"
    )).one()) == ("banking_agent_test_db", "banking_test_app")


@pytest.fixture
def owners(db_session):
    customers = [
        User(
            full_name="Repository Test Customer",
            email=f"{uuid4().hex}@example.com",
            password_hash="test-only-password-hash",
            role=UserRole.CUSTOMER.value,
            is_active=True,
        )
        for _ in range(2)
    ]
    db_session.add_all(customers)
    db_session.flush()
    return tuple(customers)


@pytest.fixture
def repo(db_session):
    return ConversationRepository(db_session)


def test_create_defaults_and_owned_lookup(repo, owners):
    owner, other = owners
    row = repo.create(user_id=owner.id)
    assert row.id.int != 0
    assert row.status == "ACTIVE"
    assert row.created_at.tzinfo is not None
    assert row.updated_at == row.created_at
    assert row.last_sequence == row.claim_generation == 0
    assert row.active_request_id is row.claim_expires_at is None
    assert repo.get_by_id_and_user_id(row.id, owner.id) is row
    assert repo.get_by_id_and_user_id(row.id, owner.id, for_update=True) is row
    assert repo.get_by_id_and_user_id(row.id, other.id) is None
    assert repo.get_by_id_and_user_id(uuid4(), owner.id) is None


def test_listing_count_and_pagination_are_owner_scoped(repo, owners, db_session):
    owner, other = owners
    rows = [repo.create(user_id=owner.id) for _ in range(3)]
    foreign = repo.create(user_id=other.id)
    # Force tied last-activity timestamps to exercise UUID tie breaking.
    moment = max(row.created_at for row in rows) + timedelta(seconds=1)
    db_session.execute(Conversation.__table__.update().where(
        Conversation.__table__.c.id.in_([row.id for row in rows]),
    ).values(updated_at=moment))
    # Core UPDATE leaves loaded instances stale until populate_existing.
    expected = sorted([row.id for row in rows], reverse=True)
    page, has_more = repo.list_page_by_user_id(owner.id, limit=2, offset=0)
    assert [row.id for row in page] == expected[:2]
    assert has_more is True
    page, has_more = repo.list_page_by_user_id(owner.id, limit=2, offset=2)
    assert [row.id for row in page] == expected[2:]
    assert has_more is False
    assert repo.list_page_by_user_id(owner.id, limit=2, offset=3) == ([], False)
    assert [row.id for row in repo.list_by_user_id(other.id)] == [foreign.id]
    assert repo.count_by_user_id(owner.id) == 3
    assert repo.count_by_user_id(other.id) == 1
    assert repo.count_by_user_id(uuid4()) == 0


def test_close_is_owned_idempotent_and_preserves_activity(repo, owners):
    owner, other = owners
    row = repo.create(user_id=owner.id)
    before = row.updated_at
    assert repo.close(conversation_id=row.id, user_id=other.id) is None
    assert row.status == "ACTIVE"
    assert repo.close(conversation_id=row.id, user_id=owner.id).status == "CLOSED"
    assert repo.close(conversation_id=row.id, user_id=owner.id).updated_at == before
    assert repo.get_by_id_and_user_id(row.id, owner.id).status == "CLOSED"


@pytest.mark.parametrize("expired", [False, True])
def test_claimed_conversation_cannot_be_closed_or_deleted(repo, owners, db_session, expired):
    row = repo.create(user_id=owners[0].id)
    request = uuid4()
    row.active_request_id = request
    row.claim_generation = 1
    row.claim_expires_at = datetime.now(timezone.utc) + timedelta(seconds=-90 if expired else 90)
    db_session.flush()
    for operation in (repo.close, repo.delete):
        with pytest.raises(ValueError, match="active request"):
            operation(conversation_id=row.id, user_id=owners[0].id)
    saved = repo.get_by_id_and_user_id(row.id, owners[0].id)
    assert saved.status == "ACTIVE"
    assert saved.active_request_id == request
    assert saved.claim_generation == 1


def test_delete_is_owner_scoped_and_cascades_only_owned_messages(repo, owners, db_session):
    owner, other = owners
    row = repo.create(user_id=owner.id)
    foreign = repo.create(user_id=other.id)
    first, retained = [
        ConversationMessage(
            conversation_id=parent.id, request_id=uuid4(),
            role="USER", content="Show my balance", sequence_number=1,
        )
        for parent in (row, foreign)
    ]
    db_session.add_all([first, retained])
    db_session.flush()
    rid, fid, mid, keep_id = row.id, foreign.id, first.id, retained.id
    assert repo.delete(conversation_id=rid, user_id=other.id) is False
    assert repo.get_by_id_and_user_id(rid, owner.id) is not None
    assert repo.delete(conversation_id=rid, user_id=owner.id) is True
    assert repo.delete(conversation_id=rid, user_id=owner.id) is False
    assert repo.get_by_id_and_user_id(rid, owner.id) is None
    assert repo.get_by_id_and_user_id(fid, other.id) is not None
    table = ConversationMessage.__table__
    assert db_session.scalar(select(table.c.id).where(table.c.id == mid)) is None
    assert db_session.scalar(select(table.c.id).where(table.c.id == keep_id)) == keep_id
    assert db_session.get(User, owner.id) is not None


def test_closed_idle_conversation_can_be_deleted(repo, owners):
    row = repo.create(user_id=owners[0].id)
    cid, uid = row.id, owners[0].id
    repo.close(conversation_id=cid, user_id=uid)
    assert repo.delete(conversation_id=cid, user_id=uid)
    assert repo.get_by_id_and_user_id(cid, uid) is None


def test_repository_changes_can_be_rolled_back_by_caller(repo, owners, db_session):
    owner = owners[0]
    with db_session.begin_nested() as tx:
        created = repo.create(user_id=owner.id)
        cid = created.id
        assert repo.get_by_id_and_user_id(cid, owner.id) is not None
        tx.rollback()
    assert repo.get_by_id_and_user_id(cid, owner.id) is None

    row = repo.create(user_id=owner.id)
    cid = row.id
    with db_session.begin_nested() as tx:
        assert repo.close(conversation_id=cid, user_id=owner.id).status == "CLOSED"
        tx.rollback()
    assert repo.get_by_id_and_user_id(cid, owner.id).status == "ACTIVE"
    with db_session.begin_nested() as tx:
        assert repo.delete(conversation_id=cid, user_id=owner.id)
        tx.rollback()
    assert repo.get_by_id_and_user_id(cid, owner.id).status == "ACTIVE"
