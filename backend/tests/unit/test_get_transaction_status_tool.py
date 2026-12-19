from datetime import datetime, timezone
from decimal import Decimal
from unittest.mock import Mock
from uuid import UUID, uuid4

import pytest

from app.agents.tools.get_transaction_status import get_transaction_status
from app.core.exceptions import NotFoundException
from app.models import TransactionStatus
from app.schemas.transaction import TransactionResponse
from app.schemas.agent_context import AgentExecutionContext
from app.schemas.agent_error import AgentException
from app.schemas.agent_tool import GetTransactionStatusArguments, AgentToolName
from app.schemas.agent_tool_result import TransactionStatusSuccess, ToolErrorCode, ToolFailure
from app.services.transaction_history_service import TransactionHistoryService

pytestmark = pytest.mark.unit


@pytest.fixture
def context():
    return AgentExecutionContext(uuid4(), uuid4(), uuid4())


@pytest.fixture
def account():
    now = datetime.now(timezone.utc)
    return TransactionResponse(id=uuid4(), source_account_id=uuid4(),
        beneficiary_id=uuid4(), amount=Decimal('500.25'), currency='INR',
        status=TransactionStatus.PENDING, description='Private description',
        created_at=now, updated_at=now)


@pytest.fixture
def service(account):
    mock = Mock(spec=TransactionHistoryService)
    mock.get_transaction.return_value = account
    return mock


@pytest.fixture
def arguments(account):
    return GetTransactionStatusArguments(transaction_id=str(account.id))


def invoke(context, service, arguments):
    return get_transaction_status(context=context, service=service, arguments=arguments)


def test_success(context, service, arguments, account):
    result = invoke(context, service, arguments)
    assert isinstance(result, TransactionStatusSuccess)
    assert result.request_id == context.request_id
    assert result.tool_name == AgentToolName.GET_TRANSACTION_STATUS
    summary = result.data.transaction
    assert summary.transaction_id == account.id
    assert summary.amount == Decimal('500.25')
    assert summary.currency == 'INR'
    assert summary.status == account.status
    assert set(summary.model_dump()) == {'transaction_id', 'amount', 'currency', 'status'}
    assert account.description not in result.model_dump_json()
    assert str(context.user_id) not in result.model_dump_json()
    service.get_transaction.assert_called_once_with(user_id=context.user_id, transaction_id=account.id)


@pytest.mark.parametrize('status', list(TransactionStatus))
def test_actual_status(context, service, arguments, account, status):
    service.get_transaction.return_value = account.model_copy(update={'status': status})
    assert invoke(context, service, arguments).data.transaction.status == status


@pytest.mark.parametrize('invalid', [None, {}, True, 'invalid', 42])
def test_invalid_arguments(context, service, invalid):
    assert invoke(context, service, invalid).error_code == ToolErrorCode.INVALID_ARGUMENTS
    service.get_transaction.assert_not_called()


@pytest.mark.parametrize('invalid', [UUID(int=0), 'invalid', None])
def test_forged_identifier(context, service, arguments, invalid):
    forged = arguments.model_copy(update={'transaction_id': invalid})
    assert invoke(context, service, forged).error_code == ToolErrorCode.INVALID_ARGUMENTS
    service.get_transaction.assert_not_called()


def test_forged_identity(context, service, arguments):
    forged = arguments.model_copy(update={'user_id': uuid4()})
    assert invoke(context, service, forged).error_code == ToolErrorCode.INVALID_ARGUMENTS
    service.get_transaction.assert_not_called()


def test_invalid_context(service, arguments):
    with pytest.raises(AgentException):
        invoke({}, service, arguments)
    service.get_transaction.assert_not_called()


def test_permission_denied(context, service, arguments, monkeypatch):
    monkeypatch.setattr(AgentExecutionContext, 'allows_tool', lambda *args: False)
    assert invoke(context, service, arguments).error_code == ToolErrorCode.ACCESS_DENIED
    service.get_transaction.assert_not_called()


def test_permission_failure(context, service, arguments, monkeypatch):
    def fail(*args):
        raise RuntimeError('private information')
    monkeypatch.setattr(AgentExecutionContext, 'allows_tool', fail)
    assert invoke(context, service, arguments).error_code == ToolErrorCode.INTERNAL_ERROR
    service.get_transaction.assert_not_called()


def test_not_found(context, service, arguments):
    service.get_transaction.side_effect = NotFoundException('private account information')
    result = invoke(context, service, arguments)
    assert isinstance(result, ToolFailure)
    assert result.error_code == ToolErrorCode.NOT_FOUND
    assert 'private account information' not in result.model_dump_json()


def test_service_failure(context, service, arguments):
    service.get_transaction.side_effect = RuntimeError('private database information')
    result = invoke(context, service, arguments)
    assert result.error_code == ToolErrorCode.INTERNAL_ERROR
    assert 'private database information' not in result.model_dump_json()


def test_wrong_transaction(context, service, arguments, account):
    service.get_transaction.return_value = account.model_copy(update={'id': uuid4()})
    assert invoke(context, service, arguments).error_code == ToolErrorCode.INTERNAL_ERROR


def test_wrong_response(context, service, arguments):
    service.get_transaction.return_value = {}
    assert invoke(context, service, arguments).error_code == ToolErrorCode.INTERNAL_ERROR


def test_invalid_amount(context, service, arguments, account):
    service.get_transaction.return_value = account.model_copy(update={'amount': Decimal('-1')})
    assert invoke(context, service, arguments).error_code == ToolErrorCode.INTERNAL_ERROR
