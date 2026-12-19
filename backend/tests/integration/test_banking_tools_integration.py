from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import select, func

from app.agents.tools.get_accounts import get_accounts
from app.agents.tools.get_account_balance import get_account_balance
from app.agents.tools.get_beneficiaries import get_beneficiaries
from app.agents.tools.get_transaction_history import get_transaction_history
from app.agents.tools.get_transaction_status import get_transaction_status
from app.agents.tools.initiate_transfer import initiate_transfer
from app.models import Account, Beneficiary, Transaction, FraudAssessment, TransferConfirmation
from app.schemas.agent_context import AgentExecutionContext
from app.schemas.agent_tool import (GetAccountsArguments, GetAccountBalanceArguments,
    GetBeneficiariesArguments, GetTransactionHistoryArguments, GetTransactionStatusArguments,
    InitiateTransferArguments)
from app.schemas.agent_tool_result import ToolErrorCode
from app.services.account_service import AccountService
from app.services.beneficiary_service import BeneficiaryService
from app.services.transaction_history_service import TransactionHistoryService
from app.services.transfer_service import TransferService
from tests.integration.test_transfer_confirmation_repository import transfer

pytestmark = pytest.mark.integration


@pytest.fixture
def prepared(db_session, transfer):
    beneficiary = db_session.get(Beneficiary, transfer.beneficiary_id)
    beneficiary.created_at = datetime.now(timezone.utc) - timedelta(days=30)
    destination = db_session.get(Account, transfer.destination_account_id)
    other = AgentExecutionContext(destination.user_id, uuid4(), uuid4())
    owner = AgentExecutionContext(transfer.customer_id, uuid4(), uuid4())
    db_session.commit()
    return transfer, owner, other


def test_accounts(db_session, prepared):
    t, owner, other = prepared
    for context, expected in [(owner, t.source_account_id), (other, t.destination_account_id)]:
        result = get_accounts(context=context, arguments=GetAccountsArguments(), service=AccountService(db_session))
        assert {a.account_id for a in result.data.accounts} == {expected}
        with db_session.begin():
            number = db_session.get(Account, expected).account_number
        assert result.data.accounts[0].masked_account_number == '****' + number[-4:]
        assert number not in result.model_dump_json()


def test_balance(db_session, prepared):
    t, owner, other = prepared
    args = GetAccountBalanceArguments(account_id=str(t.source_account_id))
    service = AccountService(db_session)
    assert get_account_balance(context=owner, arguments=args, service=service).data.account.balance == Decimal('100000.00')
    assert get_account_balance(context=other, arguments=args, service=service).error_code == ToolErrorCode.NOT_FOUND


def test_beneficiaries(db_session, prepared):
    t, owner, other = prepared
    service = BeneficiaryService(db_session)
    args = GetBeneficiariesArguments()
    result = get_beneficiaries(context=owner, arguments=args, service=service)
    assert [b.beneficiary_id for b in result.data.beneficiaries] == [t.beneficiary_id]
    assert 'Test Recipient' not in result.model_dump_json()
    assert get_beneficiaries(context=other, arguments=args, service=service).data.beneficiaries == ()
    with db_session.begin():
        db_session.get(Beneficiary, t.beneficiary_id).is_active = False
    assert get_beneficiaries(context=owner, arguments=args, service=service).data.beneficiaries == ()


def test_history(db_session, prepared):
    t, owner, other = prepared
    service = TransactionHistoryService(db_session)
    args = GetTransactionHistoryArguments(limit=1)
    result = get_transaction_history(context=owner, arguments=args, service=service).data
    assert result.total == 1 and result.transactions[0].transaction_id == t.transaction_id
    assert get_transaction_history(context=other, arguments=args, service=service).data.total == 0
    page = get_transaction_history(context=owner, arguments=GetTransactionHistoryArguments(limit=1, offset=1), service=service).data
    assert page.total == 1 and page.transactions == ()


def test_status(db_session, prepared):
    t, owner, other = prepared
    service = TransactionHistoryService(db_session)
    args = GetTransactionStatusArguments(transaction_id=str(t.transaction_id))
    assert get_transaction_status(context=owner, arguments=args, service=service).data.transaction.amount == t.amount
    assert get_transaction_status(context=other, arguments=args, service=service).error_code == ToolErrorCode.NOT_FOUND


def test_transfer_initiation_and_replay(db_session, prepared):
    t, owner, other = prepared
    service = TransferService(db_session)
    args = InitiateTransferArguments(source_account_id=str(t.source_account_id), beneficiary_id=str(t.beneficiary_id), amount='1000.00')
    key = uuid4()
    first = initiate_transfer(context=owner, arguments=args, service=service, idempotency_key=key)
    transaction_id = first.data.transaction.transaction_id
    replay = initiate_transfer(context=owner, arguments=args, service=service, idempotency_key=key)
    assert replay.data.transaction == first.data.transaction
    conflict = initiate_transfer(context=owner, arguments=args.model_copy(update={'amount': Decimal('1001.00')}), service=service, idempotency_key=key)
    assert conflict.error_code == ToolErrorCode.CONFLICT
    denied = initiate_transfer(context=other, arguments=args, service=service, idempotency_key=uuid4())
    assert denied.status == 'FAILURE'
    with db_session.begin():
        assert db_session.get(Account, t.source_account_id).balance == Decimal('100000.00')
        assert db_session.get(Account, t.destination_account_id).balance == Decimal('10000.00')
        assert db_session.scalar(select(func.count(Transaction.id)).where(Transaction.initiated_by == owner.user_id)) == 2
        assert db_session.scalar(select(func.count(Transaction.id)).where(Transaction.initiated_by == other.user_id)) == 0
        assert db_session.scalar(select(func.count(FraudAssessment.id)).where(FraudAssessment.transaction_id == transaction_id)) == 1
        confirmation = db_session.scalars(select(TransferConfirmation).where(TransferConfirmation.transaction_id == transaction_id)).one()
        assert confirmation.confirmed_at is None and confirmation.consumed_at is None
