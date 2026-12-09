from decimal import Decimal
from uuid import uuid4, UUID

import pytest
from pydantic import TypeAdapter, ValidationError
from app.models import AccountType, AccountStatus, TransactionStatus
from app.schemas.agent_tool import AgentToolName
from app.schemas.agent_tool_result import (
    AccountSummary, BeneficiarySummary, TransactionSummary,
    GetAccountsResult, GetAccountBalanceResult, GetBeneficiariesResult,
    GetTransactionHistoryResult, GetTransactionStatusResult,
    InitiateTransferResult, AgentToolResult, ToolErrorCode, ToolFailure,
)

pytestmark = pytest.mark.unit
adapter = TypeAdapter(AgentToolResult)


def account(**changes):
    return AccountSummary(**(dict(account_id=uuid4(), masked_account_number='****1234',
        account_type=AccountType.SAVINGS, status=AccountStatus.ACTIVE,
        balance=Decimal('100.00'), currency='INR') | changes))


def transaction(**changes):
    return TransactionSummary(**(dict(transaction_id=uuid4(), amount=Decimal('10.00'),
        currency='INR', status=TransactionStatus.PENDING) | changes))


@pytest.mark.parametrize('name,make_data', [
    (AgentToolName.GET_ACCOUNTS, lambda: GetAccountsResult(accounts=(account(),))),
    (AgentToolName.GET_ACCOUNT_BALANCE, lambda: GetAccountBalanceResult(account=account())),
    (AgentToolName.GET_BENEFICIARIES, lambda: GetBeneficiariesResult(beneficiaries=(
        BeneficiarySummary(beneficiary_id=uuid4(), masked_account_number='****1234', is_active=True),))),
    (AgentToolName.GET_TRANSACTION_HISTORY, lambda: GetTransactionHistoryResult(
        transactions=(transaction(),), total=1, limit=20, offset=0)),
    (AgentToolName.GET_TRANSACTION_STATUS, lambda: GetTransactionStatusResult(transaction=transaction())),
    (AgentToolName.INITIATE_TRANSFER, lambda: InitiateTransferResult(transaction=transaction())),
])
def test_success(name, make_data):
    result = adapter.validate_python(dict(status='SUCCESS', tool_name=name,
        request_id=uuid4(), data=make_data()))
    assert result.tool_name == name
    assert adapter.validate_json(adapter.dump_json(result)) == result


@pytest.mark.parametrize('changes', [dict(balance=-1), dict(balance=1.5),
    dict(balance=True), dict(balance=Decimal('NaN')), dict(balance=Decimal('1.001')),
    dict(balance=Decimal('10000000000000000')), dict(currency='USD'),
    dict(masked_account_number='123456789'), dict(account_id=UUID(int=0)),
    dict(account_number='123456789'), dict(password='secret')])
def test_invalid_account(changes):
    with pytest.raises(ValidationError):
        account(**changes)


@pytest.mark.parametrize('changes', [dict(amount=Decimal('0')), dict(amount=Decimal('-1')),
    dict(amount=1.0), dict(amount=Decimal('Infinity')), dict(amount=Decimal('0.001')),
    dict(status='SUCCESS'), dict(description='private'), dict(transaction_id=UUID(int=0))])
def test_invalid_transaction(changes):
    with pytest.raises(ValidationError):
        transaction(**changes)


@pytest.mark.parametrize('status', list(TransactionStatus))
def test_preserve_actual_transfer_status(status):
    result = InitiateTransferResult(transaction=transaction(status=status))
    assert result.transaction.status == status


def test_failure():
    result = adapter.validate_python(dict(status='FAILURE', request_id=uuid4(),
        tool_name=AgentToolName.GET_ACCOUNTS, error_code=ToolErrorCode.NOT_FOUND))
    assert isinstance(result, ToolFailure)


@pytest.mark.parametrize('changes', [dict(data=GetAccountsResult(accounts=())),
    dict(error_code='arbitrary error'), dict(message='raw exception'), dict(request_id=UUID(int=0))])
def test_invalid_failure(changes):
    with pytest.raises(ValidationError):
        adapter.validate_python(dict(status='FAILURE', request_id=uuid4(),
            tool_name=AgentToolName.GET_ACCOUNTS, error_code=ToolErrorCode.NOT_FOUND) | changes)


def test_mismatched_success():
    with pytest.raises(ValidationError):
        adapter.validate_python(dict(status='SUCCESS', request_id=uuid4(),
            tool_name=AgentToolName.GET_ACCOUNTS, data=GetAccountBalanceResult(account=account())))


def test_duplicate_accounts():
    item = account()
    with pytest.raises(ValidationError):
        GetAccountsResult(accounts=(item,item))


def test_duplicate_beneficiaries():
    item = BeneficiarySummary(beneficiary_id=uuid4(), masked_account_number='****', is_active=True)
    with pytest.raises(ValidationError):
        GetBeneficiariesResult(beneficiaries=(item,item))


@pytest.mark.parametrize('changes', [dict(total=2), dict(limit=0), dict(offset=10001), dict(limit=True)])
def test_invalid_page(changes):
    with pytest.raises(ValidationError):
        GetTransactionHistoryResult(**(dict(transactions=(transaction(),), total=1, limit=20, offset=0) | changes))


def test_duplicate_transactions():
    item = transaction()
    with pytest.raises(ValidationError):
        GetTransactionHistoryResult(transactions=(item,item), total=2, limit=20, offset=0)


def test_empty_page():
    assert GetTransactionHistoryResult(transactions=(), total=1, limit=20, offset=1).transactions == ()


def test_immutable():
    item = account()
    with pytest.raises(ValidationError):
        item.balance = Decimal('0')


def test_account_limit():
    with pytest.raises(ValidationError):
        GetAccountsResult(accounts=tuple(account() for _ in range(101)))
