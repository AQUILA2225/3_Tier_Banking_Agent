from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import pytest
from pydantic import ValidationError

from app.schemas.agent_conversation import (
    ConversationResponse, ConversationMessageResponse,
    ConversationListResponse, ConversationHistoryResponse,
)

pytestmark = pytest.mark.unit
NOW = datetime(2026, 12, 9, tzinfo=timezone.utc)
CID = uuid4()


def conversation(**changes):
    data = dict(conversation_id=CID, status="ACTIVE", created_at=NOW,
                updated_at=NOW)
    return ConversationResponse(**(data | changes))


def message(**changes):
    data = dict(message_id=uuid4(), conversation_id=CID, request_id=uuid4(),
                role="USER", content="Check balance", sequence_number=1,
                created_at=NOW)
    return ConversationMessageResponse(**(data | changes))


def history(items=(), **changes):
    data = dict(conversation_id=CID, items=items, limit=10, offset=0,
                has_more=False)
    return ConversationHistoryResponse(**(data | changes))


def listing(items=(), **changes):
    data = dict(items=items, limit=10, offset=0, has_more=False)
    return ConversationListResponse(**(data | changes))


def test_conversation_valid():
    assert conversation().status.value == "ACTIVE"
    assert conversation(status="CLOSED").status.value == "CLOSED"


@pytest.mark.parametrize("changes", [
    {"status": "UNKNOWN"}, {"conversation_id": UUID(int=0)},
    {"created_at": NOW.replace(tzinfo=None)},
    {"updated_at": NOW - timedelta(seconds=1)}, {"user_id": uuid4()},
])
def test_invalid_conversation(changes):
    with pytest.raises(ValidationError):
        conversation(**changes)


def test_utc_normalization():
    local = NOW.astimezone(timezone(timedelta(hours=5, minutes=30)))
    assert conversation(created_at=local).created_at.tzinfo == timezone.utc
    assert message(created_at=local).created_at.tzinfo == timezone.utc


@pytest.mark.parametrize("changes", [
    {"role": "SYSTEM"}, {"role": "TOOL"}, {"content": " "},
    {"content": "x" * 2001}, {"content": "x\x00"}, {"content": 123},
    {"sequence_number": 0}, {"sequence_number": True},
    {"sequence_number": "1"}, {"sequence_number": 2147483648},
    {"message_id": UUID(int=0)}, {"request_id": UUID(int=0)},
    {"conversation_id": UUID(int=0)}, {"created_at": NOW.replace(tzinfo=None)},
    {"user_id": uuid4()}, {"role": "ASSISTANT", "content": "x" * 4001},
])
def test_invalid_message(changes):
    with pytest.raises(ValidationError):
        message(**changes)


def test_message_boundaries():
    assert len(message(content="x" * 2000).content) == 2000
    assert len(message(role="ASSISTANT", content="x" * 4000).content) == 4000


def test_valid_history():
    first = message()
    second = message(sequence_number=3, role="ASSISTANT")
    assert history((first, second)).items == (first, second)
    assert history().items == ()


@pytest.mark.parametrize("changes", [
    {"limit": 0}, {"limit": 101}, {"offset": -1}, {"offset": 10001},
    {"limit": True}, {"offset": "0"}, {"has_more": "false"},
    {"has_more": True},
])
def test_invalid_page(changes):
    for factory in (history, listing):
        with pytest.raises(ValidationError):
            factory(**changes)


def test_cross_conversation():
    with pytest.raises(ValidationError):
        history((message(conversation_id=uuid4()),))


def test_history_order_and_duplicates():
    first = message()
    second = message(sequence_number=2)
    for items in ((second, first), (first, first),
                  (first, message(sequence_number=2, message_id=first.message_id)),
                  (first, message())):
        with pytest.raises(ValidationError):
            history(items)


def test_page_size():
    with pytest.raises(ValidationError):
        history((message(), message(sequence_number=2)), limit=1)
    with pytest.raises(ValidationError):
        listing((conversation(), conversation(conversation_id=uuid4())), limit=1)


def test_list_duplicates():
    with pytest.raises(ValidationError):
        listing((conversation(), conversation()))


def test_valid_list_and_serialization():
    result = listing((conversation(),), limit=1, has_more=True)
    assert result.model_dump(mode="json")["items"][0]["conversation_id"] == str(CID)
    assert history((message(),), limit=1, has_more=True).has_more


def test_immutable():
    with pytest.raises(ValidationError):
        conversation().status = "CLOSED"
    with pytest.raises(ValidationError):
        message().content = "changed"
    assert isinstance(history([message()]).items, tuple)
