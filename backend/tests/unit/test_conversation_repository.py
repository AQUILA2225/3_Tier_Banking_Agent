"""Unit checks for repository scope, limits and transaction ownership."""
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock
from uuid import UUID, uuid4

import pytest
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import Session

from app.models.conversation import Conversation
from app.repositories.conversation_repository import ConversationRepository

pytestmark = pytest.mark.unit


@pytest.fixture
def db():
    return Mock(spec=Session)


@pytest.fixture
def repo(db):
    return ConversationRepository(db)


def compiled(statement):
    query = statement.compile(dialect=postgresql.dialect())
    return str(query), query.params


def item(**changes):
    return Conversation(**({
        "id": uuid4(), "user_id": uuid4(), "status": "ACTIVE",
        "last_sequence": 0, "claim_generation": 0,
    } | changes))


def no_transaction_end(db):
    db.commit.assert_not_called()
    db.rollback.assert_not_called()
    db.close.assert_not_called()


def test_create_flushes_only(repo, db):
    owner = uuid4()
    created = repo.create(user_id=owner)
    assert created.user_id == owner
    assert created.status == "ACTIVE"
    assert created.last_sequence == created.claim_generation == 0
    db.add.assert_called_once_with(created)
    db.flush.assert_called_once_with()
    no_transaction_end(db)


@pytest.mark.parametrize("for_update", [False, True])
def test_lookup_always_scoped(repo, db, for_update):
    row = item()
    db.scalar.return_value = row
    assert repo.get_by_id_and_user_id(row.id, row.user_id, for_update=for_update) is row
    statement = db.scalar.call_args.args[0]
    sql, params = compiled(statement)
    assert "WHERE conversations.id =" in sql
    assert "AND conversations.user_id =" in sql
    assert set(params.values()) == {row.id, row.user_id}
    assert ("FOR UPDATE" in sql) is for_update
    assert statement.get_execution_options()["populate_existing"] is True
    no_transaction_end(db)


def test_missing_lookup(repo, db):
    db.scalar.return_value = None
    assert repo.get_by_id_and_user_id(uuid4(), uuid4()) is None


@pytest.mark.parametrize("bad", [None, True, 1, "", "abc", str(uuid4()), UUID(int=0)])
def test_invalid_ids_rejected_before_sql(repo, db, bad):
    good = uuid4()
    for action in (
        lambda: repo.create(user_id=bad),
        lambda: repo.get_by_id_and_user_id(bad, good),
        lambda: repo.get_by_id_and_user_id(good, bad),
        lambda: repo.list_by_user_id(bad),
        lambda: repo.list_page_by_user_id(bad),
        lambda: repo.count_by_user_id(bad),
        lambda: repo.close(conversation_id=good, user_id=bad),
        lambda: repo.delete(conversation_id=bad, user_id=good),
    ):
        with pytest.raises(ValueError):
            action()
    assert not db.mock_calls


@pytest.mark.parametrize("bad", [0, 1, None, "true"])
def test_invalid_lock_option(repo, db, bad):
    with pytest.raises(ValueError):
        repo.get_by_id_and_user_id(uuid4(), uuid4(), for_update=bad)
    assert not db.mock_calls


@pytest.mark.parametrize("limit,offset", [
    (0, 0), (101, 0), (True, 0), ("10", 0), (None, 0),
    (10, -1), (10, 10001), (10, False), (10, "0"),
])
def test_invalid_pages_are_rejected_before_sql(repo, db, limit, offset):
    for method in (repo.list_by_user_id, repo.list_page_by_user_id):
        with pytest.raises(ValueError):
            method(uuid4(), limit=limit, offset=offset)
    assert not db.mock_calls


def test_list_uses_stable_owner_order_and_bounds(repo, db):
    owner = uuid4()
    rows = [item(user_id=owner)]
    db.scalars.return_value.all.return_value = rows
    assert repo.list_by_user_id(owner, limit=100, offset=10000) == rows
    sql, params = compiled(db.scalars.call_args.args[0])
    assert "WHERE conversations.user_id =" in sql
    assert "ORDER BY conversations.updated_at DESC, conversations.id DESC" in sql
    assert set(params.values()) == {owner, 100, 10000}
    no_transaction_end(db)


@pytest.mark.parametrize("size,expected", [(0, False), (1, False), (2, False), (3, True)])
def test_page_uses_lookahead_and_never_returns_extra_row(repo, db, size, expected):
    owner = uuid4()
    rows = [item(user_id=owner) for _ in range(size)]
    db.scalars.return_value.all.return_value = rows
    page, has_more = repo.list_page_by_user_id(owner, limit=2, offset=0)
    assert page == rows[:2]
    assert has_more is expected
    sql, params = compiled(db.scalars.call_args.args[0])
    assert "WHERE conversations.user_id =" in sql
    assert set(params.values()) == {owner, 3, 0}
    db.scalar.assert_not_called()


@pytest.mark.parametrize("value,expected", [(None, 0), (0, 0), (3, 3)])
def test_count_is_owner_scoped(repo, db, value, expected):
    owner = uuid4()
    db.scalar.return_value = value
    assert repo.count_by_user_id(owner) == expected
    sql, params = compiled(db.scalar.call_args.args[0])
    assert "count(conversations.id)" in sql
    assert "WHERE conversations.user_id =" in sql
    assert set(params.values()) == {owner}


def test_close_locks_and_preserves_activity(repo, db):
    row = item(updated_at=datetime.now(timezone.utc))
    before = row.updated_at
    db.scalar.return_value = row
    assert repo.close(conversation_id=row.id, user_id=row.user_id) is row
    assert row.status == "CLOSED"
    assert row.updated_at == before
    assert "FOR UPDATE" in compiled(db.scalar.call_args.args[0])[0]
    db.flush.assert_called_once_with()
    no_transaction_end(db)


def test_close_is_idempotent(repo, db):
    row = item(status="CLOSED")
    db.scalar.return_value = row
    assert repo.close(conversation_id=row.id, user_id=row.user_id) is row
    db.flush.assert_not_called()


def test_missing_close_delete_are_uniform(repo, db):
    db.scalar.return_value = None
    assert repo.close(conversation_id=uuid4(), user_id=uuid4()) is None
    assert repo.delete(conversation_id=uuid4(), user_id=uuid4()) is False
    db.delete.assert_not_called()
    db.flush.assert_not_called()


@pytest.mark.parametrize("method", ["close", "delete"])
@pytest.mark.parametrize("expired", [True, False])
def test_active_or_expired_claim_blocks_mutation(repo, db, method, expired):
    offset = -90 if expired else 90
    row = item(
        active_request_id=uuid4(), claim_generation=1,
        claim_expires_at=datetime.now(timezone.utc) + timedelta(seconds=offset),
    )
    db.scalar.return_value = row
    with pytest.raises(ValueError, match="active request"):
        getattr(repo, method)(conversation_id=row.id, user_id=row.user_id)
    assert row.status == "ACTIVE"
    assert row.active_request_id is not None
    db.delete.assert_not_called()
    db.flush.assert_not_called()
    no_transaction_end(db)


@pytest.mark.parametrize("status", ["ACTIVE", "CLOSED"])
def test_delete_owned_idle_locks_and_flushes(repo, db, status):
    row = item(status=status)
    db.scalar.return_value = row
    assert repo.delete(conversation_id=row.id, user_id=row.user_id) is True
    assert "FOR UPDATE" in compiled(db.scalar.call_args.args[0])[0]
    db.delete.assert_called_once_with(row)
    db.flush.assert_called_once_with()
    no_transaction_end(db)


@pytest.mark.parametrize("method", ["close", "delete"])
def test_unexpected_status_fails_closed(repo, db, method):
    row = item(status="FORGED")
    db.scalar.return_value = row
    with pytest.raises(ValueError, match="Invalid conversation status"):
        getattr(repo, method)(conversation_id=row.id, user_id=row.user_id)
    db.delete.assert_not_called()
    db.flush.assert_not_called()


def test_flush_error_propagates_to_transaction_owner(repo, db):
    db.flush.side_effect = RuntimeError("synthetic failure")
    with pytest.raises(RuntimeError):
        repo.create(user_id=uuid4())
    no_transaction_end(db)
