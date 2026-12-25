"""PostgreSQL integration tests for conversation memory."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from threading import Barrier
from uuid import uuid4

import pytest
from sqlalchemy import delete, func, select, text
from sqlalchemy.orm import Session

from app.core.exceptions import NotFoundException
from app.models import (
    Account,
    AccountStatus,
    AccountType,
    Beneficiary,
    Transaction,
    TransactionStatus,
    User,
    UserRole,
)
from app.models.conversation import Conversation
from app.models.conversation_message import ConversationMessage
from app.repositories.conversation_message_repository import (
    ConversationMessageRepository,
)
from app.repositories.transfer_confirmation_repository import (
    TransferConfirmationRepository,
)
from app.schemas.confirmation import TransferSnapshot
from app.services.conversation_claim import (
    ConversationClaimError,
    ConversationClaimService,
)
from app.services.conversation_history import (
    ConversationHistoryService,
)
from app.services.conversation_persistence import (
    ConversationPersistenceError,
    ConversationPersistenceService,
    PersistenceStatus,
)
from app.services.conversation_retention import (
    ConversationRetentionError,
    ConversationRetentionService,
)
from app.services.conversation_service import (
    ConversationService,
)


pytestmark = pytest.mark.integration

SAFE_USER = "Show my accounts"
SAFE_ASSISTANT = "Your accounts are available."


# --------------------------------------------------
# Helpers and fixtures
# --------------------------------------------------


def create_user(db):
    user = User(
        full_name="Conversation Integration Customer",
        email=f"{uuid4().hex}@example.com",
        password_hash="test-only-password-hash",
        role=UserRole.CUSTOMER.value,
        is_active=True,
    )

    db.add(user)
    db.flush()

    return user.id


@pytest.fixture
def owners(db_session):
    with db_session.begin():
        owner_id = create_user(db_session)
        other_id = create_user(db_session)

    return owner_id, other_id


@pytest.fixture
def conversation(db_session, owners):
    owner_id, _ = owners

    response = ConversationService(
        db_session,
    ).create_conversation(owner_id)

    return owner_id, response.conversation_id


def acquire(db, conversation):
    owner_id, conversation_id = conversation

    return ConversationClaimService(db).acquire(
        user_id=owner_id,
        conversation_id=conversation_id,
    )


def persist(
    db,
    conversation,
    claim,
    *,
    user_message=SAFE_USER,
    assistant_message=SAFE_ASSISTANT,
    input_approved=True,
    output_approved=True,
    service=None,
):
    owner_id, conversation_id = conversation

    if service is None:
        service = ConversationPersistenceService(db)

    return service.persist_turn(
        user_id=owner_id,
        conversation_id=conversation_id,
        request_id=claim.request_id,
        claim_generation=claim.generation,
        user_message=user_message,
        assistant_message=assistant_message,
        input_approved=input_approved,
        output_approved=output_approved,
    )


def release(db, conversation, claim):
    owner_id, conversation_id = conversation

    ConversationClaimService(db).release(
        user_id=owner_id,
        conversation_id=conversation_id,
        request_id=claim.request_id,
        generation=claim.generation,
        worker_stopped=True,
        financial_state_resolved=True,
    )


def message_count(db, conversation_id):
    return db.scalar(
        select(func.count(ConversationMessage.id))
        .where(
            ConversationMessage.conversation_id
            == conversation_id
        )
    )


def expire_conversation(db, conversation_id):
    old_time = datetime.now(
        timezone.utc,
    ) - timedelta(days=31)

    with db.begin():
        row = db.get(Conversation, conversation_id)

        row.created_at = old_time
        row.updated_at = old_time


# --------------------------------------------------
# 1. Atomic persistence
# --------------------------------------------------


def test_completed_turn_persisted(
    db_session,
    conversation,
):
    owner_id, conversation_id = conversation

    claim = acquire(db_session, conversation)

    result = persist(
        db_session,
        conversation,
        claim,
    )

    assert result is PersistenceStatus.STORED

    with db_session.begin():
        row = db_session.get(
            Conversation,
            conversation_id,
        )

        messages = ConversationMessageRepository(
            db_session,
        ).list_by_request_id(
            conversation_id=conversation_id,
            user_id=owner_id,
            request_id=claim.request_id,
        )

        assert len(messages) == 2

        assert [m.role for m in messages] == [
            "USER",
            "ASSISTANT",
        ]

        assert [m.sequence_number for m in messages] == [
            1,
            2,
        ]

        assert messages[0].content == SAFE_USER
        assert messages[1].content == SAFE_ASSISTANT

        assert row.last_sequence == 2
        assert row.active_request_id is None
        assert row.claim_expires_at is None
        assert row.claim_generation == claim.generation


# --------------------------------------------------
# 2. Idempotency
# --------------------------------------------------


def test_duplicate_request_does_not_duplicate_messages(
    db_session,
    conversation,
):
    claim = acquire(db_session, conversation)

    assert persist(
        db_session,
        conversation,
        claim,
    ) is PersistenceStatus.STORED

    assert persist(
        db_session,
        conversation,
        claim,
    ) is PersistenceStatus.ALREADY_STORED

    with db_session.begin():
        assert message_count(
            db_session,
            conversation[1],
        ) == 2


def test_conflicting_duplicate_request_rejected(
    db_session,
    conversation,
):
    claim = acquire(db_session, conversation)

    persist(db_session, conversation, claim)

    with pytest.raises(ConversationPersistenceError):
        persist(
            db_session,
            conversation,
            claim,
            assistant_message="Your accounts are ready.",
        )

    with db_session.begin():
        assert message_count(
            db_session,
            conversation[1],
        ) == 2


# --------------------------------------------------
# 3. Deterministic message ordering
# --------------------------------------------------


def test_multiple_turns_have_ordered_sequences(
    db_session,
    conversation,
):
    owner_id, conversation_id = conversation

    for _ in range(3):
        claim = acquire(db_session, conversation)

        assert persist(
            db_session,
            conversation,
            claim,
        ) is PersistenceStatus.STORED

    with db_session.begin():
        messages = ConversationMessageRepository(
            db_session,
        ).list_by_conversation_id(
            conversation_id=conversation_id,
            user_id=owner_id,
        )

        assert len(messages) == 6

        assert [
            message.sequence_number
            for message in messages
        ] == list(range(1, 7))

        row = db_session.get(
            Conversation,
            conversation_id,
        )

        assert row.last_sequence == 6
        assert row.claim_generation == 3


# --------------------------------------------------
# 4. Real database rollback
# --------------------------------------------------


def test_second_message_failure_rolls_back_first(
    db_session,
    conversation,
    monkeypatch,
):
    claim = acquire(db_session, conversation)

    service = ConversationPersistenceService(
        db_session,
    )

    original_create = service.messages.create
    calls = 0

    def fail_second_insert(**kwargs):
        nonlocal calls

        calls += 1

        if calls == 2:
            # Force a real PostgreSQL constraint failure
            # by inserting a duplicate sequence number.
            kwargs["sequence_number"] = 1

        return original_create(**kwargs)

    monkeypatch.setattr(
        service.messages,
        "create",
        fail_second_insert,
    )

    with pytest.raises(ConversationPersistenceError):
        persist(
            db_session,
            conversation,
            claim,
            service=service,
        )

    assert calls == 2

    with db_session.begin():
        assert message_count(
            db_session,
            conversation[1],
        ) == 0

        row = db_session.get(
            Conversation,
            conversation[1],
        )

        assert row.last_sequence == 0
        assert row.active_request_id == claim.request_id
        assert row.claim_generation == claim.generation

    # The original request can persist safely after
    # the failed database transaction is rolled back.
    assert persist(
        db_session,
        conversation,
        claim,
    ) is PersistenceStatus.STORED


# --------------------------------------------------
# 5. Populated history ownership isolation
# --------------------------------------------------


def test_foreign_customer_cannot_read_messages(
    db_session,
    conversation,
    owners,
):
    _, other_id = owners
    _, conversation_id = conversation

    claim = acquire(db_session, conversation)

    persist(db_session, conversation, claim)

    with db_session.begin():
        repository = ConversationMessageRepository(
            db_session,
        )

        assert repository.list_by_conversation_id(
            conversation_id=conversation_id,
            user_id=other_id,
        ) == []

        assert repository.list_recent_by_conversation_id(
            conversation_id=conversation_id,
            user_id=other_id,
        ) == []

        assert repository.list_by_request_id(
            conversation_id=conversation_id,
            user_id=other_id,
            request_id=claim.request_id,
        ) == []

        assert repository.count_by_conversation_id(
            conversation_id=conversation_id,
            user_id=other_id,
        ) == 0

        assert repository.list_page_by_conversation_id(
            conversation_id=conversation_id,
            user_id=other_id,
        ) == ([], False)

        # Confirm messages actually exist.
        assert message_count(
            db_session,
            conversation_id,
        ) == 2


def test_foreign_customer_cannot_load_history(
    db_session,
    conversation,
    owners,
):
    _, other_id = owners

    claim = acquire(db_session, conversation)

    persist(db_session, conversation, claim)

    service = ConversationHistoryService(
        db_session,
        count_tokens=lambda _: 100,
    )

    with pytest.raises(NotFoundException):
        service.load_history(
            user_id=other_id,
            conversation_id=conversation[1],
            request_id=uuid4(),
            message=SAFE_USER,
        )


def test_owner_can_load_persisted_history(
    db_session,
    conversation,
):
    owner_id, conversation_id = conversation

    claim = acquire(db_session, conversation)

    persist(db_session, conversation, claim)

    history = ConversationHistoryService(
        db_session,
        count_tokens=lambda _: 100,
    ).load_history(
        user_id=owner_id,
        conversation_id=conversation_id,
        request_id=uuid4(),
        message=SAFE_USER,
    )

    assert len(history) == 2

    assert history[0].content == SAFE_USER
    assert history[1].content == SAFE_ASSISTANT


def test_foreign_customer_cannot_persist(
    db_session,
    conversation,
    owners,
):
    _, other_id = owners

    claim = acquire(db_session, conversation)

    with pytest.raises(ConversationPersistenceError):
        persist(
            db_session,
            (other_id, conversation[1]),
            claim,
        )

    with db_session.begin():
        assert message_count(
            db_session,
            conversation[1],
        ) == 0


# --------------------------------------------------
# 6. Privacy and rejected responses
# --------------------------------------------------


@pytest.mark.parametrize(
    "user_message,assistant_message,input_ok,output_ok",
    [
        ("My OTP is 123456", SAFE_ASSISTANT, True, True),
        (SAFE_USER, "Balance is ₹5000", True, True),
        (SAFE_USER, SAFE_ASSISTANT, False, True),
        (SAFE_USER, SAFE_ASSISTANT, True, False),
    ],
)
def test_rejected_turn_never_reaches_database(
    db_session,
    conversation,
    user_message,
    assistant_message,
    input_ok,
    output_ok,
):
    claim = acquire(db_session, conversation)

    result = persist(
        db_session,
        conversation,
        claim,
        user_message=user_message,
        assistant_message=assistant_message,
        input_approved=input_ok,
        output_approved=output_ok,
    )

    assert result is PersistenceStatus.SKIPPED

    with db_session.begin():
        assert message_count(
            db_session,
            conversation[1],
        ) == 0

        row = db_session.get(
            Conversation,
            conversation[1],
        )

        assert row.last_sequence == 0
        assert row.active_request_id == claim.request_id


# --------------------------------------------------
# 7. Claim generation and recovery
# --------------------------------------------------


def test_second_claim_rejected(
    db_session,
    conversation,
):
    acquire(db_session, conversation)

    with pytest.raises(ConversationClaimError):
        acquire(db_session, conversation)


def test_stale_worker_cannot_persist_or_release(
    db_session,
    conversation,
):
    old_claim = acquire(db_session, conversation)

    release(db_session, conversation, old_claim)

    new_claim = acquire(db_session, conversation)

    assert (
        new_claim.generation
        == old_claim.generation + 1
    )

    with pytest.raises(ConversationPersistenceError):
        persist(
            db_session,
            conversation,
            old_claim,
        )

    with pytest.raises(ConversationClaimError):
        release(
            db_session,
            conversation,
            old_claim,
        )

    with db_session.begin():
        row = db_session.get(
            Conversation,
            conversation[1],
        )

        assert (
            row.active_request_id
            == new_claim.request_id
        )

        assert (
            row.claim_generation
            == new_claim.generation
        )


def test_expired_claim_cannot_be_replaced_automatically(
    db_session,
    conversation,
):
    claim = acquire(db_session, conversation)

    with db_session.begin():
        row = db_session.get(
            Conversation,
            conversation[1],
        )

        row.claim_expires_at = (
            datetime.now(timezone.utc)
            - timedelta(seconds=60)
        )

    with pytest.raises(ConversationClaimError):
        acquire(db_session, conversation)

    with pytest.raises(ConversationPersistenceError):
        persist(db_session, conversation, claim)

    release(db_session, conversation, claim)

    new_claim = acquire(db_session, conversation)

    assert new_claim.generation == claim.generation + 1


# --------------------------------------------------
# 8. Actual concurrent PostgreSQL connections
# --------------------------------------------------


def test_concurrent_claim_acquisition(test_engine):
    owner_id = None
    conversation_id = None

    try:
        # Committed setup is necessary because independent
        # PostgreSQL connections cannot see uncommitted rows.
        with Session(
            test_engine,
            expire_on_commit=False,
        ) as db:
            with db.begin():
                owner_id = create_user(db)

                row = Conversation(user_id=owner_id)

                db.add(row)
                db.flush()

                conversation_id = row.id

        barrier = Barrier(2, timeout=10)

        def worker():
            with Session(
                test_engine,
                expire_on_commit=False,
            ) as db:

                with db.begin():
                    db.execute(
                        text(
                            "SET statement_timeout = '10s'"
                        )
                    )

                barrier.wait()

                try:
                    claim = ConversationClaimService(
                        db,
                    ).acquire(
                        user_id=owner_id,
                        conversation_id=conversation_id,
                    )

                    return claim

                except ConversationClaimError:
                    return None

        with ThreadPoolExecutor(
            max_workers=2,
        ) as executor:
            futures = [
                executor.submit(worker)
                for _ in range(2)
            ]

            results = [
                future.result(timeout=30)
                for future in futures
            ]

        winners = [
            claim
            for claim in results
            if claim is not None
        ]

        assert len(winners) == 1

        with Session(test_engine) as db:
            row = db.get(
                Conversation,
                conversation_id,
            )

            assert row is not None
            assert row.claim_generation == 1

            assert (
                row.active_request_id
                == winners[0].request_id
            )

    finally:
        # Remove only records created by this test.
        # Never truncate shared tables.
        if owner_id is not None:
            with Session(test_engine) as db:
                with db.begin():
                    if conversation_id is not None:
                        db.execute(
                            delete(Conversation).where(
                                Conversation.id
                                == conversation_id,
                                Conversation.user_id
                                == owner_id,
                            )
                        )

                    db.execute(
                        delete(User).where(
                            User.id == owner_id,
                        )
                    )


# --------------------------------------------------
# 9. Retention and deletion
# --------------------------------------------------


def test_retention_deletes_expired_conversation(
    db_session,
    conversation,
):
    claim = acquire(db_session, conversation)

    persist(db_session, conversation, claim)

    expire_conversation(
        db_session,
        conversation[1],
    )

    deleted = ConversationRetentionService(
        db_session,
    ).cleanup_expired()

    assert deleted >= 1

    with db_session.begin():
        assert db_session.get(
            Conversation,
            conversation[1],
        ) is None

        assert message_count(
            db_session,
            conversation[1],
        ) == 0


def test_retention_preserves_recent_conversation(
    db_session,
    conversation,
):
    claim = acquire(db_session, conversation)

    persist(db_session, conversation, claim)

    ConversationRetentionService(
        db_session,
    ).cleanup_expired()

    with db_session.begin():
        assert db_session.get(
            Conversation,
            conversation[1],
        ) is not None

        assert message_count(
            db_session,
            conversation[1],
        ) == 2


@pytest.mark.parametrize("expired_claim", [True, False])
def test_retention_preserves_unresolved_claim(
    db_session,
    conversation,
    expired_claim,
):
    claim = acquire(db_session, conversation)

    expire_conversation(
        db_session,
        conversation[1],
    )

    if expired_claim:
        with db_session.begin():
            row = db_session.get(
                Conversation,
                conversation[1],
            )

            row.claim_expires_at = (
                datetime.now(timezone.utc)
                - timedelta(seconds=60)
            )

    ConversationRetentionService(
        db_session,
    ).cleanup_expired()

    with db_session.begin():
        row = db_session.get(
            Conversation,
            conversation[1],
        )

        assert row is not None
        assert row.active_request_id == claim.request_id


def test_retention_rollback_restores_deleted_messages(
    db_session,
    conversation,
    monkeypatch,
):
    claim = acquire(db_session, conversation)

    persist(db_session, conversation, claim)

    expire_conversation(
        db_session,
        conversation[1],
    )

    service = ConversationRetentionService(
        db_session,
    )

    original_delete = service.conversations.delete

    def delete_then_fail(**kwargs):
        original_delete(**kwargs)

        raise RuntimeError(
            "Synthetic retention failure"
        )

    monkeypatch.setattr(
        service.conversations,
        "delete",
        delete_then_fail,
    )

    with pytest.raises(ConversationRetentionError):
        service.cleanup_expired()

    with db_session.begin():
        assert db_session.get(
            Conversation,
            conversation[1],
        ) is not None

        assert message_count(
            db_session,
            conversation[1],
        ) == 2


# --------------------------------------------------
# 10. Financial record preservation
# --------------------------------------------------


@pytest.fixture
def financial_records(db_session, owners):
    owner_id, recipient_id = owners

    with db_session.begin():
        source = Account(
            user_id=owner_id,
            account_number=str(uuid4().int)[:20],
            account_type=AccountType.SAVINGS.value,
            balance=Decimal("100000.00"),
            currency="INR",
            status=AccountStatus.ACTIVE.value,
        )

        destination = Account(
            user_id=recipient_id,
            account_number=str(uuid4().int)[:20],
            account_type=AccountType.SAVINGS.value,
            balance=Decimal("10000.00"),
            currency="INR",
            status=AccountStatus.ACTIVE.value,
        )

        db_session.add_all([source, destination])
        db_session.flush()

        beneficiary = Beneficiary(
            user_id=owner_id,
            account_id=destination.id,
            nickname="Test Recipient",
            is_active=True,
        )

        db_session.add(beneficiary)
        db_session.flush()

        transaction = Transaction(
            initiated_by=owner_id,
            source_account_id=source.id,
            destination_account_id=destination.id,
            beneficiary_id=beneficiary.id,
            amount=Decimal("5000.50"),
            currency="INR",
            status=TransactionStatus.PENDING.value,
            idempotency_key=uuid4(),
            description="Synthetic test payment",
        )

        db_session.add(transaction)
        db_session.flush()

        snapshot = TransferSnapshot(
            customer_id=owner_id,
            transaction_id=transaction.id,
            source_account_id=source.id,
            destination_account_id=destination.id,
            beneficiary_id=beneficiary.id,
            amount=transaction.amount,
            currency=transaction.currency,
            description=transaction.description,
        )

        now = datetime.now(timezone.utc)

        confirmation = TransferConfirmationRepository(
            db_session,
        ).create(
            transfer=snapshot,
            issued_at=now,
            expires_at=now + timedelta(seconds=300),
        )

        db_session.flush()

        return {
            "source_id": source.id,
            "destination_id": destination.id,
            "beneficiary_id": beneficiary.id,
            "transaction_id": transaction.id,
            "confirmation_id": confirmation.id,
        }


@pytest.mark.parametrize(
    "deletion_method",
    ["manual", "retention"],
)
def test_conversation_deletion_preserves_financial_records(
    db_session,
    conversation,
    financial_records,
    deletion_method,
):
    from app.models import TransferConfirmation

    owner_id, conversation_id = conversation

    claim = acquire(db_session, conversation)

    persist(db_session, conversation, claim)

    if deletion_method == "manual":
        ConversationService(
            db_session,
        ).delete_conversation(
            owner_id,
            conversation_id,
        )

    else:
        expire_conversation(
            db_session,
            conversation_id,
        )

        ConversationRetentionService(
            db_session,
        ).cleanup_expired()

    with db_session.begin():
        assert db_session.get(
            Conversation,
            conversation_id,
        ) is None

        assert message_count(
            db_session,
            conversation_id,
        ) == 0

        source = db_session.get(
            Account,
            financial_records["source_id"],
        )

        destination = db_session.get(
            Account,
            financial_records["destination_id"],
        )

        beneficiary = db_session.get(
            Beneficiary,
            financial_records["beneficiary_id"],
        )

        transaction = db_session.get(
            Transaction,
            financial_records["transaction_id"],
        )

        confirmation = db_session.get(
            TransferConfirmation,
            financial_records["confirmation_id"],
        )

        assert source is not None
        assert destination is not None
        assert beneficiary is not None
        assert transaction is not None
        assert confirmation is not None

        assert source.balance == Decimal("100000.00")
        assert destination.balance == Decimal("10000.00")

        assert beneficiary.is_active is True

        assert transaction.amount == Decimal("5000.50")

        assert (
            transaction.status
            == TransactionStatus.PENDING.value
        )