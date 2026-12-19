from decimal import Decimal
from unittest.mock import Mock
from uuid import UUID, uuid4

import pytest

from app.agents.tools.get_account_balance import get_account_balance
from app.core.exceptions import NotFoundException
from app.models import AccountType, AccountStatus
from app.schemas.account import AccountBalanceResponse
from app.schemas.agent_context import AgentExecutionContext
from app.schemas.agent_error import AgentException
from app.schemas.agent_tool import GetAccountBalanceArguments, AgentToolName
from app.schemas.agent_tool_result import BalanceSuccess, ToolErrorCode, ToolFailure
from app.services.account_service import AccountService

pytestmark = pytest.mark.unit


@pytest.fixture
def context():
    return AgentExecutionContext(uuid4(), uuid4(), uuid4())


@pytest.fixture
def account():
    return AccountBalanceResponse(id=uuid4(), account_number='123456789012',
                                  account_type=AccountType.SAVINGS,
                                  status=AccountStatus.ACTIVE,
                                  balance=Decimal('100.25'), currency='INR')


@pytest.fixture
def service(account):
    mock = Mock(spec=AccountService)
    mock.get_balance.return_value = account
    return mock


@pytest.fixture
def arguments(account):
    return GetAccountBalanceArguments(account_id=str(account.id))


def invoke(context, service, arguments):
    return get_account_balance(context=context, service=service, arguments=arguments)


def test_success(context, service, arguments, account):
    result = invoke(context, service, arguments)
    assert isinstance(result, BalanceSuccess)
    assert result.request_id == context.request_id
    assert result.tool_name == AgentToolName.GET_ACCOUNT_BALANCE
    summary = result.data.account
    assert summary.account_id == account.id
    assert summary.masked_account_number == '****9012'
    assert summary.balance == Decimal('100.25')
    assert summary.currency == 'INR'
    assert summary.status == account.status
    assert summary.account_type == account.account_type
    assert account.account_number not in result.model_dump_json()
    assert str(context.user_id) not in result.model_dump_json()
    service.get_balance.assert_called_once_with(user_id=context.user_id, account_id=account.id)


@pytest.mark.parametrize('balance', [Decimal('0.00'), Decimal('9999999999999999.99')])
def test_exact_balance(context, service, arguments, account, balance):
    service.get_balance.return_value = account.model_copy(update={'balance': balance})
    assert invoke(context, service, arguments).data.account.balance == balance


@pytest.mark.parametrize('invalid', [None, {}, True, 'invalid', 42])
def test_invalid_arguments(context, service, invalid):
    assert invoke(context, service, invalid).error_code == ToolErrorCode.INVALID_ARGUMENTS
    service.get_balance.assert_not_called()


@pytest.mark.parametrize('invalid', [UUID(int=0), 'invalid', None])
def test_forged_identifier(context, service, arguments, invalid):
    forged = arguments.model_copy(update={'account_id': invalid})
    assert invoke(context, service, forged).error_code == ToolErrorCode.INVALID_ARGUMENTS
    service.get_balance.assert_not_called()


def test_forged_identity(context, service, arguments):
    forged = arguments.model_copy(update={'user_id': uuid4()})
    assert invoke(context, service, forged).error_code == ToolErrorCode.INVALID_ARGUMENTS
    service.get_balance.assert_not_called()


def test_invalid_context(service, arguments):
    with pytest.raises(AgentException):
        invoke({}, service, arguments)
    service.get_balance.assert_not_called()


def test_permission_denied(context, service, arguments, monkeypatch):
    monkeypatch.setattr(AgentExecutionContext, 'allows_tool', lambda *args: False)
    assert invoke(context, service, arguments).error_code == ToolErrorCode.ACCESS_DENIED
    service.get_balance.assert_not_called()


def test_permission_failure(context, service, arguments, monkeypatch):
    def fail(*args):
        raise RuntimeError('private information')
    monkeypatch.setattr(AgentExecutionContext, 'allows_tool', fail)
    assert invoke(context, service, arguments).error_code == ToolErrorCode.INTERNAL_ERROR
    service.get_balance.assert_not_called()


def test_not_found(context, service, arguments):
    service.get_balance.side_effect = NotFoundException('private account information')
    result = invoke(context, service, arguments)
    assert isinstance(result, ToolFailure)
    assert result.error_code == ToolErrorCode.NOT_FOUND
    assert 'private account information' not in result.model_dump_json()


def test_service_failure(context, service, arguments):
    service.get_balance.side_effect = RuntimeError('private database information')
    result = invoke(context, service, arguments)
    assert result.error_code == ToolErrorCode.INTERNAL_ERROR
    assert 'private database information' not in result.model_dump_json()


@pytest.mark.parametrize('number', ['1234', '', 'abcd1234', '１２３４５６', '1'*21])
def test_invalid_number(context, service, arguments, account, number):
    service.get_balance.return_value = account.model_copy(update={'account_number': number})
    assert invoke(context, service, arguments).error_code == ToolErrorCode.INTERNAL_ERROR


def test_wrong_account(context, service, arguments, account):
    service.get_balance.return_value = account.model_copy(update={'id': uuid4()})
    assert invoke(context, service, arguments).error_code == ToolErrorCode.INTERNAL_ERROR


def test_wrong_response(context, service, arguments):
    service.get_balance.return_value = {}
    assert invoke(context, service, arguments).error_code == ToolErrorCode.INTERNAL_ERROR


def test_invalid_balance(context, service, arguments, account):
    service.get_balance.return_value = account.model_copy(update={'balance': -1})
    assert invoke(context, service, arguments).error_code == ToolErrorCode.INTERNAL_ERROR
