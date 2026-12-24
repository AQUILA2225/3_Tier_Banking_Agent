from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock
from uuid import UUID, uuid4

import pytest

from app.services.conversation_claim import (
    ConversationClaim,
    ConversationClaimError,
    ConversationClaimService,
    MAX_CLAIM_GENERATION,
)


@pytest.fixture
def setup():
    db = MagicMock()
    service = ConversationClaimService(db)

    service.authorization = Mock()
    service.messages = Mock()

    now = datetime.now(timezone.utc)

    conversation = SimpleNamespace(
        id=uuid4(),
        user_id=uuid4(),
        active_request_id=None,
        claim_expires_at=None,
        claim_generation=0,
        last_sequence=0,
        updated_at=now,
    )

    service.authorization.require_active_owner.return_value = (
        conversation
    )
    service.messages.list_by_request_id.return_value = []

    return service, db, conversation


def owner_args(conversation):
    return {
        "user_id": conversation.user_id,
        "conversation_id": conversation.id,
    }


def acquire(service, conversation):
    return service.acquire(**owner_args(conversation))


def claim_args(conversation, claim):
    return {
        **owner_args(conversation),
        "request_id": claim.request_id,
        "generation": claim.generation,
    }


def release(service, conversation, claim):
    service.release(
        **claim_args(conversation, claim),
        worker_stopped=True,
        financial_state_resolved=True,
    )


def test_acquire_claim(setup):
    service, db, conversation = setup
    previous_activity = conversation.updated_at

    claim = acquire(service, conversation)

    assert isinstance(claim, ConversationClaim)
    assert claim.request_id == conversation.active_request_id
    assert claim.generation == conversation.claim_generation == 1
    assert claim.expires_at == conversation.claim_expires_at
    assert claim.expires_at > datetime.now(timezone.utc)
    assert conversation.updated_at == previous_activity
    assert conversation.last_sequence == 0

    db.flush.assert_called_once()


def test_acquire_uses_owner_lock(setup):
    service, _, conversation = setup

    acquire(service, conversation)

    service.authorization.require_active_owner.assert_called_once_with(
        **owner_args(conversation),
        for_update=True,
    )


def test_second_request_rejected(setup):
    service, _, conversation = setup

    first = acquire(service, conversation)

    with pytest.raises(ConversationClaimError):
        acquire(service, conversation)

    assert conversation.active_request_id == first.request_id
    assert conversation.claim_generation == first.generation


def test_expired_claim_not_replaced(setup):
    service, _, conversation = setup

    claim = acquire(service, conversation)
    conversation.claim_expires_at = (
        datetime.now(timezone.utc) - timedelta(seconds=1)
    )

    with pytest.raises(ConversationClaimError):
        acquire(service, conversation)

    assert conversation.active_request_id == claim.request_id


def test_current_claim_accepted(setup):
    service, _, conversation = setup
    claim = acquire(service, conversation)

    service.require_current(
        **claim_args(conversation, claim)
    )


def test_expired_claim_rejected(setup):
    service, _, conversation = setup
    claim = acquire(service, conversation)

    conversation.claim_expires_at = (
        datetime.now(timezone.utc) - timedelta(seconds=1)
    )

    with pytest.raises(ConversationClaimError):
        service.require_current(
            **claim_args(conversation, claim)
        )


def test_release_preserves_metadata(setup):
    service, _, conversation = setup

    activity = conversation.updated_at
    claim = acquire(service, conversation)

    release(service, conversation, claim)

    assert conversation.active_request_id is None
    assert conversation.claim_expires_at is None
    assert conversation.claim_generation == 1
    assert conversation.updated_at == activity
    assert conversation.last_sequence == 0


def test_generation_increases(setup):
    service, _, conversation = setup

    first = acquire(service, conversation)
    release(service, conversation, first)

    second = acquire(service, conversation)

    assert second.generation == first.generation + 1
    assert second.request_id != first.request_id


def test_stale_worker_cannot_release_new_claim(setup):
    service, _, conversation = setup

    first = acquire(service, conversation)
    release(service, conversation, first)
    second = acquire(service, conversation)

    with pytest.raises(ConversationClaimError):
        release(service, conversation, first)

    assert conversation.active_request_id == second.request_id
    assert conversation.claim_generation == second.generation


def test_stale_worker_cannot_pass_current_check(setup):
    service, _, conversation = setup

    first = acquire(service, conversation)
    release(service, conversation, first)
    acquire(service, conversation)

    with pytest.raises(ConversationClaimError):
        service.require_current(
            **claim_args(conversation, first)
        )


@pytest.mark.parametrize(
    "worker_stopped,financial_state_resolved",
    [
        (False, True),
        (True, False),
        (False, False),
        (1, True),
        (True, 1),
        (None, True),
    ],
)
def test_unconfirmed_recovery_rejected(
    setup,
    worker_stopped,
    financial_state_resolved,
):
    service, _, conversation = setup
    claim = acquire(service, conversation)

    with pytest.raises(ConversationClaimError):
        service.release(
            **claim_args(conversation, claim),
            worker_stopped=worker_stopped,
            financial_state_resolved=financial_state_resolved,
        )

    assert conversation.active_request_id == claim.request_id


def test_expired_claim_can_be_safely_recovered(setup):
    service, _, conversation = setup
    claim = acquire(service, conversation)

    conversation.claim_expires_at = (
        datetime.now(timezone.utc) - timedelta(seconds=1)
    )

    release(service, conversation, claim)

    assert conversation.active_request_id is None
    assert conversation.claim_expires_at is None


def test_wrong_request_rejected(setup):
    service, _, conversation = setup
    claim = acquire(service, conversation)

    args = claim_args(conversation, claim)
    args["request_id"] = uuid4()

    with pytest.raises(ConversationClaimError):
        service.require_current(**args)


def test_wrong_generation_rejected(setup):
    service, _, conversation = setup
    claim = acquire(service, conversation)

    args = claim_args(conversation, claim)
    args["generation"] += 1

    with pytest.raises(ConversationClaimError):
        service.require_current(**args)


def test_unauthorized_acquire_rejected(setup):
    service, db, conversation = setup

    service.authorization.require_active_owner.side_effect = (
        PermissionError()
    )

    with pytest.raises(ConversationClaimError):
        acquire(service, conversation)

    db.flush.assert_not_called()


def test_generation_overflow_rejected(setup):
    service, _, conversation = setup

    conversation.claim_generation = MAX_CLAIM_GENERATION

    with pytest.raises(ConversationClaimError):
        acquire(service, conversation)


def test_request_collision_rejected(setup):
    service, db, conversation = setup

    service.messages.list_by_request_id.return_value = [Mock()]

    with pytest.raises(ConversationClaimError):
        acquire(service, conversation)

    db.flush.assert_not_called()


@pytest.mark.parametrize(
    "value",
    [None, True, "300", 0, -1, 3601],
)
def test_invalid_ttl_rejected(value):
    with pytest.raises(ConversationClaimError):
        ConversationClaimService(
            MagicMock(),
            ttl_seconds=value,
        )


@pytest.mark.parametrize(
    "value",
    [None, "invalid", UUID(int=0)],
)
def test_invalid_identifier_rejected(setup, value):
    service, _, conversation = setup

    with pytest.raises(ConversationClaimError):
        service.acquire(
            user_id=value,
            conversation_id=conversation.id,
        )


@pytest.mark.parametrize(
    "generation",
    [True, 0, -1, "1", MAX_CLAIM_GENERATION + 1],
)
def test_invalid_generation_rejected(setup, generation):
    service, _, conversation = setup
    claim = acquire(service, conversation)

    args = claim_args(conversation, claim)
    args["generation"] = generation

    with pytest.raises(ConversationClaimError):
        service.require_current(**args)


def test_database_failure_returns_safe_error(setup):
    service, db, conversation = setup

    db.flush.side_effect = RuntimeError(
        "Sensitive database details"
    )

    with pytest.raises(
        ConversationClaimError,
        match="Unable to acquire conversation claim.",
    ):
        acquire(service, conversation)

    assert db.begin.return_value.__exit__.call_args.args[0] is not None


def test_commit_failure_returns_safe_error(setup):
    service, db, conversation = setup

    db.begin.return_value.__exit__.side_effect = RuntimeError(
        "Commit failed"
    )

    with pytest.raises(ConversationClaimError):
        acquire(service, conversation)