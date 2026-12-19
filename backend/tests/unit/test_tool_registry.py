"""Regression checks for the immutable backend-only banking tool registry."""
from dataclasses import FrozenInstanceError
from inspect import signature
from types import MappingProxyType
from typing import get_type_hints
from uuid import uuid4

import pytest

from app.agents.tools import tool_registry as registry
from app.agents.tools.get_accounts import get_accounts
from app.agents.tools.get_account_balance import get_account_balance
from app.agents.tools.get_beneficiaries import get_beneficiaries
from app.agents.tools.get_transaction_history import get_transaction_history
from app.agents.tools.get_transaction_status import get_transaction_status
from app.agents.tools.initiate_transfer import initiate_transfer
from app.core.permissions import Permission, has_all_permissions
from app.models import UserRole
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

pytestmark = pytest.mark.unit

CASES = (
    (AgentToolName.GET_ACCOUNTS, GetAccountsArguments, AccountsSuccess, AccountService, get_accounts, Permission.ACCOUNT_READ, registry.ToolAccess.READ),
    (AgentToolName.GET_ACCOUNT_BALANCE, GetAccountBalanceArguments, BalanceSuccess, AccountService, get_account_balance, Permission.ACCOUNT_READ, registry.ToolAccess.READ),
    (AgentToolName.GET_BENEFICIARIES, GetBeneficiariesArguments, BeneficiariesSuccess, BeneficiaryService, get_beneficiaries, Permission.BENEFICIARY_READ, registry.ToolAccess.READ),
    (AgentToolName.GET_TRANSACTION_HISTORY, GetTransactionHistoryArguments, HistorySuccess, TransactionHistoryService, get_transaction_history, Permission.TRANSACTION_READ, registry.ToolAccess.READ),
    (AgentToolName.GET_TRANSACTION_STATUS, GetTransactionStatusArguments, TransactionStatusSuccess, TransactionHistoryService, get_transaction_status, Permission.TRANSACTION_READ, registry.ToolAccess.READ),
    (AgentToolName.INITIATE_TRANSFER, InitiateTransferArguments, InitiateTransferSuccess, TransferService, initiate_transfer, Permission.TRANSFER_INITIATE, registry.ToolAccess.WRITE),
)


def test_exact_allowlist_and_order():
    definitions = registry.list_tool_definitions()
    assert type(definitions) is tuple
    assert len(definitions) == len(AgentToolName) == 6
    assert tuple(d.name for d in definitions) == tuple(row[0] for row in CASES)
    assert set(d.name for d in definitions) == set(AgentToolName)


@pytest.mark.parametrize('name,args,result,service,handler,permission,access', CASES)
def test_exact_tool_contract(name, args, result, service, handler, permission, access):
    definition = registry.get_tool_definition(name)
    assert type(definition) is registry.ToolDefinition
    assert definition.name is name
    assert definition.argument_model is args
    assert definition.success_model is result
    assert definition.service_type is service
    assert definition.handler is handler
    assert definition.permission is permission
    assert definition.access is access
    assert definition.required_permissions == frozenset((Permission.AGENT_USE, permission))
    assert type(definition.required_permissions) is frozenset
    assert definition.requires_idempotency_key is (name is AgentToolName.INITIATE_TRANSFER)
    assert registry.get_tool_definition(name) is definition
    hints = get_type_hints(handler)
    assert hints['arguments'] is args
    assert hints['service'] is service
    assert hints['return'] == result | ToolFailure
    assert ('idempotency_key' in signature(handler).parameters) is definition.requires_idempotency_key


@pytest.mark.parametrize('name', list(AgentToolName))
def test_permissions_align_with_trusted_context(name):
    definition = registry.get_tool_definition(name)
    context = AgentExecutionContext(uuid4(), uuid4(), uuid4())
    assert context.allows_tool(name) is True
    assert has_all_permissions(UserRole.CUSTOMER, *definition.required_permissions)
    assert not has_all_permissions(UserRole.REVIEWER, *definition.required_permissions)
    assert not has_all_permissions(UserRole.ADMIN, *definition.required_permissions)


def test_only_transfer_is_write():
    definitions = registry.list_tool_definitions()
    assert [d.name for d in definitions if d.access is registry.ToolAccess.WRITE] == [AgentToolName.INITIATE_TRANSFER]
    assert sum(d.access is registry.ToolAccess.READ for d in definitions) == 5


@pytest.mark.parametrize('value', [*[name.value for name in AgentToolName], None, True, 123, [], {}, '', 'GET_ACCOUNTS', ' get_accounts', 'get_accounts ', 'execute_transfer', 'confirm_transfer', 'approve_transfer', 'execute_sql', 'run_python', 'disable_fraud_detection'])
def test_untrusted_names_cannot_resolve(value):
    with pytest.raises(ValueError, match='^Invalid banking tool name\\.$'):
        registry.get_tool_definition(value)


def test_mapping_is_read_only():
    mapping = registry._BANKING_TOOL_REGISTRY
    name = AgentToolName.GET_ACCOUNTS
    original = mapping[name]
    assert type(mapping) is MappingProxyType
    with pytest.raises(TypeError):
        mapping[name] = registry.get_tool_definition(AgentToolName.INITIATE_TRANSFER)
    with pytest.raises(TypeError):
        del mapping[name]
    assert mapping[name] is original


@pytest.mark.parametrize('field,new_value', [
    ('name', AgentToolName.INITIATE_TRANSFER),
    ('argument_model', InitiateTransferArguments),
    ('success_model', InitiateTransferSuccess),
    ('service_type', TransferService),
    ('handler', initiate_transfer),
    ('permission', Permission.TRANSFER_INITIATE),
    ('access', registry.ToolAccess.WRITE),
])
def test_definition_is_frozen(field, new_value):
    definition = registry.get_tool_definition(AgentToolName.GET_ACCOUNTS)
    original = getattr(definition, field)
    with pytest.raises(FrozenInstanceError):
        setattr(definition, field, new_value)
    assert getattr(definition, field) is original
    assert not hasattr(definition, '__dict__')


def test_enumeration_cannot_change_registry():
    definitions = registry.list_tool_definitions()
    changed = definitions[1:]
    assert len(changed) == 5
    assert registry.list_tool_definitions() == definitions


def test_no_handler_or_service_invocation_during_lookup(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail('Registry lookup must not invoke a banking service.')
    for service_type in (AccountService, BeneficiaryService, TransactionHistoryService, TransferService):
        monkeypatch.setattr(service_type, '__init__', forbidden)
    for name in AgentToolName:
        assert registry.get_tool_definition(name).name is name
    assert len(registry.list_tool_definitions()) == 6

def test_missing_entry_fails_closed(monkeypatch):
    monkeypatch.setattr(registry, '_BANKING_TOOL_REGISTRY', MappingProxyType({}))
    with pytest.raises(ValueError, match='^Invalid banking tool name\\.$'):
        registry.get_tool_definition(AgentToolName.GET_ACCOUNTS)
