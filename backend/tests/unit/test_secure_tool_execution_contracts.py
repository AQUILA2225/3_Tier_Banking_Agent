"""Contract checks for the existing components, not executor implementation tests."""
from inspect import Parameter, signature
from typing import get_type_hints
from uuid import uuid4

import pytest

from app.agents.tools.get_accounts import get_accounts
from app.agents.tools.get_account_balance import get_account_balance
from app.agents.tools.get_beneficiaries import get_beneficiaries
from app.agents.tools.get_transaction_history import get_transaction_history
from app.agents.tools.get_transaction_status import get_transaction_status
from app.agents.tools.initiate_transfer import initiate_transfer
from app.schemas.agent_context import AgentExecutionContext
from app.schemas.agent_tool import (
    AgentToolName, GetAccountsArguments, GetAccountBalanceArguments,
    GetBeneficiariesArguments, GetTransactionHistoryArguments,
    GetTransactionStatusArguments, InitiateTransferArguments,
)
from app.schemas.agent_tool_result import (
    AccountsSuccess, BalanceSuccess, BeneficiariesSuccess, HistorySuccess,
    TransactionStatusSuccess, InitiateTransferSuccess, ToolFailure,
)
from app.services.account_service import AccountService
from app.services.beneficiary_service import BeneficiaryService
from app.services.transaction_history_service import TransactionHistoryService
from app.services.transfer_service import TransferService
from app.services.guardrail_service import GuardrailService
from app.services.guardrail_audit_service import GuardrailAuditService
from app.guardrails.config import DEFAULT_GUARDRAIL_CONFIG

pytestmark = pytest.mark.unit

CASES = (
    (AgentToolName.GET_ACCOUNTS, get_accounts, GetAccountsArguments, AccountsSuccess, AccountService, 'list_accounts', {'user_id'}, set()),
    (AgentToolName.GET_ACCOUNT_BALANCE, get_account_balance, GetAccountBalanceArguments, BalanceSuccess, AccountService, 'get_balance', {'user_id', 'account_id'}, {'account_id'}),
    (AgentToolName.GET_BENEFICIARIES, get_beneficiaries, GetBeneficiariesArguments, BeneficiariesSuccess, BeneficiaryService, 'list_beneficiaries', {'user_id'}, set()),
    (AgentToolName.GET_TRANSACTION_HISTORY, get_transaction_history, GetTransactionHistoryArguments, HistorySuccess, TransactionHistoryService, 'list_transactions', {'user_id', 'limit', 'offset'}, {'limit', 'offset'}),
    (AgentToolName.GET_TRANSACTION_STATUS, get_transaction_status, GetTransactionStatusArguments, TransactionStatusSuccess, TransactionHistoryService, 'get_transaction', {'user_id', 'transaction_id'}, {'transaction_id'}),
    (AgentToolName.INITIATE_TRANSFER, initiate_transfer, InitiateTransferArguments, InitiateTransferSuccess, TransferService, 'initiate_transfer', {'user_id', 'request', 'request_id'}, {'source_account_id', 'beneficiary_id', 'amount', 'description'}),
)


def test_exact_allowlist():
    assert len(CASES) == len(AgentToolName) == 6
    assert {case[0] for case in CASES} == set(AgentToolName)


@pytest.mark.parametrize('name,handler,args,result,service,method,service_fields,model_fields', CASES)
def test_handler_contract(name, handler, args, result, service, method, service_fields, model_fields):
    expected = {'context', 'arguments', 'service'}
    if name is AgentToolName.INITIATE_TRANSFER:
        expected.add('idempotency_key')
    params = signature(handler).parameters
    assert set(params) == expected
    assert all(p.kind is Parameter.KEYWORD_ONLY and p.default is Parameter.empty for p in params.values())
    hints = get_type_hints(handler)
    assert hints['context'] is AgentExecutionContext
    assert hints['arguments'] is args
    assert hints['service'] is service
    assert hints['return'] == result | ToolFailure
    assert set(args.model_fields) == model_fields
    assert args.model_config['extra'] == 'forbid'
    assert args.model_config['frozen'] is True
    assert args.model_config['strict'] is True
    assert result.model_config['revalidate_instances'] == 'always'
    assert result.model_config['extra'] == 'forbid'
    assert set(result.model_fields) == {'request_id', 'status', 'tool_name', 'data'}


@pytest.mark.parametrize('name,handler,args,result,service,method,service_fields,model_fields', CASES)
def test_service_keyword_contract(name, handler, args, result, service, method, service_fields, model_fields):
    params = signature(getattr(service, method)).parameters
    assert set(params) - {'self'} == service_fields
    assert all(params[key].kind in (Parameter.POSITIONAL_OR_KEYWORD, Parameter.KEYWORD_ONLY) for key in service_fields)


@pytest.mark.parametrize('name', list(AgentToolName))
def test_customer_context_permission_contract(name):
    context = AgentExecutionContext(uuid4(), uuid4(), uuid4())
    assert context.allows_tool(name) is True

def test_audited_guardrail_contract():
    params = signature(GuardrailService.evaluate_tool_audited).parameters
    assert set(params) == {'self', 'tool_name', 'arguments_json', 'completed_calls', 'user_id', 'request_id'}
    for key in ('completed_calls', 'user_id', 'request_id'):
        assert params[key].kind is Parameter.KEYWORD_ONLY
    assert params['completed_calls'].default is Parameter.empty
    assert set(signature(GuardrailAuditService.record_independent).parameters) == {'record'}


def test_default_budget_contract():
    assert DEFAULT_GUARDRAIL_CONFIG.max_tool_calls == 5
