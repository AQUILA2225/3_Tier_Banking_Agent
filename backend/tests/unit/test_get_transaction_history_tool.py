from datetime import datetime, timezone
from decimal import Decimal
from unittest.mock import Mock
from uuid import uuid4

import pytest

from app.agents.tools.get_transaction_history import get_transaction_history
from app.models import TransactionStatus
from app.schemas.agent_context import AgentExecutionContext
from app.schemas.agent_error import AgentException
from app.schemas.agent_tool import AgentToolName, GetTransactionHistoryArguments
from app.schemas.agent_tool_result import HistorySuccess, ToolErrorCode
from app.schemas.transaction import TransactionListResponse, TransactionResponse
from app.services.transaction_history_service import TransactionHistoryService

pytestmark = pytest.mark.unit


@pytest.fixture
def context():
    return AgentExecutionContext(uuid4(), uuid4(), uuid4())


@pytest.fixture
def transaction():
    now = datetime.now(timezone.utc)
    return TransactionResponse(id=uuid4(), source_account_id=uuid4(),
        beneficiary_id=uuid4(), amount=Decimal('500.25'), currency='INR',
        status=TransactionStatus.PENDING, description='Private description',
        created_at=now, updated_at=now)


@pytest.fixture
def service(transaction):
    mock = Mock(spec=TransactionHistoryService)
    mock.list_transactions.return_value = TransactionListResponse(
        transactions=(transaction,), total=1, limit=20, offset=0)
    return mock


def invoke(context, service, arguments=GetTransactionHistoryArguments()):
    return get_transaction_history(context=context, service=service, arguments=arguments)


def test_success(context, service, transaction):
    result = invoke(context, service)
    assert isinstance(result, HistorySuccess)
    assert result.request_id == context.request_id
    assert result.tool_name == AgentToolName.GET_TRANSACTION_HISTORY
    item = result.data.transactions[0]
    assert item.transaction_id == transaction.id
    assert item.amount == Decimal('500.25')
    assert item.status == transaction.status
    assert item.currency == 'INR'
    assert set(item.model_dump()) == {'transaction_id', 'amount', 'currency', 'status'}
    assert transaction.description not in result.model_dump_json()
    assert str(context.user_id) not in result.model_dump_json()
    service.list_transactions.assert_called_once_with(user_id=context.user_id, limit=20, offset=0)


@pytest.mark.parametrize('limit,offset,total', [(1,0,1),(100,10000,10000),(20,0,0),(20,10,5)])
def test_pagination(context, service, transaction, limit, offset, total):
    items = (transaction,) if total > offset else ()
    service.list_transactions.return_value = TransactionListResponse(
        transactions=items, total=total, limit=limit, offset=offset)
    result = invoke(context, service, GetTransactionHistoryArguments(limit=limit, offset=offset))
    assert isinstance(result, HistorySuccess)
    assert (result.data.limit, result.data.offset, result.data.total) == (limit, offset, total)
    service.list_transactions.assert_called_once_with(user_id=context.user_id, limit=limit, offset=offset)


@pytest.mark.parametrize('arguments', [None, {}, True,
    GetTransactionHistoryArguments.model_construct(limit=0),
    GetTransactionHistoryArguments.model_construct(limit=101),
    GetTransactionHistoryArguments.model_construct(limit=True),
    GetTransactionHistoryArguments.model_construct(offset=-1),
    GetTransactionHistoryArguments.model_construct(offset=10001),
    GetTransactionHistoryArguments().model_copy(update={'user_id': uuid4()})])
def test_invalid_arguments(context, service, arguments):
    assert invoke(context, service, arguments).error_code == ToolErrorCode.INVALID_ARGUMENTS
    service.list_transactions.assert_not_called()


def test_invalid_context(service):
    with pytest.raises(AgentException):
        invoke({}, service)
    service.list_transactions.assert_not_called()


def test_permission_denied(context, service, monkeypatch):
    monkeypatch.setattr(AgentExecutionContext, 'allows_tool', lambda *args: False)
    assert invoke(context, service).error_code == ToolErrorCode.ACCESS_DENIED
    service.list_transactions.assert_not_called()


@pytest.mark.parametrize('changes', [dict(limit=1), dict(offset=1), dict(total=2),
    dict(total=True), dict(limit=True), dict(offset=False), dict(transactions=[]),
    dict(transactions=({},))])
def test_invalid_response(context, service, changes):
    service.list_transactions.return_value = service.list_transactions.return_value.model_copy(update=changes)
    assert invoke(context, service).error_code == ToolErrorCode.INTERNAL_ERROR


def test_duplicate(context, service, transaction):
    service.list_transactions.return_value = TransactionListResponse(
        transactions=(transaction, transaction), total=2, limit=20, offset=0)
    assert invoke(context, service).error_code == ToolErrorCode.INTERNAL_ERROR


def test_invalid_amount(context, service, transaction):
    service.list_transactions.return_value = TransactionListResponse.model_construct(
        transactions=(transaction.model_copy(update={'amount': Decimal('NaN')}),),
        total=1, limit=20, offset=0)
    assert invoke(context, service).error_code == ToolErrorCode.INTERNAL_ERROR


def test_service_failure(context, service):
    service.list_transactions.side_effect = RuntimeError('private database details')
    result = invoke(context, service)
    assert result.error_code == ToolErrorCode.INTERNAL_ERROR
    assert 'private database details' not in result.model_dump_json()
