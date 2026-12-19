from datetime import datetime, timezone
from decimal import Decimal
from unittest.mock import Mock
from uuid import uuid4

import pytest

from app.agents.tools.get_accounts import get_accounts
from app.models import AccountType, AccountStatus
from app.schemas.account import AccountListResponse, AccountResponse
from app.schemas.agent_context import AgentExecutionContext
from app.schemas.agent_error import AgentException
from app.schemas.agent_tool import GetAccountsArguments, AgentToolName
from app.schemas.agent_tool_result import AccountsSuccess, ToolFailure, ToolErrorCode
from app.services.account_service import AccountService

pytestmark = pytest.mark.unit


@pytest.fixture
def context():
    return AgentExecutionContext(uuid4(), uuid4(), uuid4())


@pytest.fixture
def account():
    now = datetime.now(timezone.utc)
    return AccountResponse(id=uuid4(), account_number='123456789012',
                           account_type=AccountType.SAVINGS, status=AccountStatus.ACTIVE,
                           balance=Decimal('100.25'), currency='INR', created_at=now, updated_at=now)


@pytest.fixture
def service(account):
    mock = Mock(spec=AccountService)
    mock.list_accounts.return_value = AccountListResponse(accounts=(account,))
    return mock


def invoke(context, service, arguments=None):
    return get_accounts(context=context, service=service,
                        arguments=GetAccountsArguments() if arguments is None else arguments)


def test_success(context, service, account):
    result = invoke(context, service)
    assert isinstance(result, AccountsSuccess)
    assert result.request_id == context.request_id
    assert result.tool_name == AgentToolName.GET_ACCOUNTS
    summary = result.data.accounts[0]
    assert summary.account_id == account.id
    assert summary.masked_account_number == '****9012'
    assert summary.balance == Decimal('100.25')
    assert summary.status == account.status
    assert summary.account_type == account.account_type
    assert summary.currency == 'INR'
    assert account.account_number not in result.model_dump_json()
    assert str(context.user_id) not in result.model_dump_json()
    service.list_accounts.assert_called_once_with(user_id=context.user_id)


def test_empty(context, service):
    service.list_accounts.return_value = AccountListResponse(accounts=())
    assert invoke(context, service).data.accounts == ()


def test_multiple(context, service, account):
    second = account.model_copy(update={'id': uuid4()})
    service.list_accounts.return_value = AccountListResponse(accounts=(account, second))
    assert len(invoke(context, service).data.accounts) == 2


@pytest.mark.parametrize('arguments', [{}, {'user_id': 'other'}, 'invalid', True, 42])
def test_invalid_arguments(context, service, arguments):
    assert invoke(context, service, arguments).error_code == ToolErrorCode.INVALID_ARGUMENTS
    service.list_accounts.assert_not_called()


def test_invalid_context(service):
    with pytest.raises(AgentException):
        invoke({}, service)
    service.list_accounts.assert_not_called()


def test_permission_denied(context, service, monkeypatch):
    monkeypatch.setattr(AgentExecutionContext, 'allows_tool', lambda *args: False)
    assert invoke(context, service).error_code == ToolErrorCode.ACCESS_DENIED
    service.list_accounts.assert_not_called()


def test_service_failure(context, service):
    service.list_accounts.side_effect = RuntimeError('private database information')
    result = invoke(context, service)
    assert isinstance(result, ToolFailure)
    assert result.error_code == ToolErrorCode.INTERNAL_ERROR
    assert 'private database information' not in result.model_dump_json()


@pytest.mark.parametrize('number', ['1234', '', 'abcd1234', '１２３４５６', '1'*21])
def test_invalid_account_number(context, service, account, number):
    service.list_accounts.return_value = AccountListResponse(accounts=(
        account.model_copy(update={'account_number': number}),))
    assert invoke(context, service).error_code == ToolErrorCode.INTERNAL_ERROR


def test_duplicate_accounts(context, service, account):
    service.list_accounts.return_value = AccountListResponse(accounts=(account, account))
    assert invoke(context, service).error_code == ToolErrorCode.INTERNAL_ERROR


def test_oversized_result(context, service, account):
    service.list_accounts.return_value = AccountListResponse(accounts=tuple(
        account.model_copy(update={'id': uuid4()}) for _ in range(101)))
    assert invoke(context, service).error_code == ToolErrorCode.INTERNAL_ERROR


def test_wrong_response(context, service):
    service.list_accounts.return_value = {'accounts': []}
    assert invoke(context, service).error_code == ToolErrorCode.INTERNAL_ERROR
