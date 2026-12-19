"""Static backend-only tool metadata. Never bind these handlers to the LLM."""
from dataclasses import dataclass
from enum import Enum
from types import MappingProxyType
from typing import Callable, Mapping

from app.agents.tools.get_accounts import get_accounts
from app.agents.tools.get_account_balance import get_account_balance
from app.agents.tools.get_beneficiaries import get_beneficiaries
from app.agents.tools.get_transaction_history import get_transaction_history
from app.agents.tools.get_transaction_status import get_transaction_status
from app.agents.tools.initiate_transfer import initiate_transfer
from app.core.permissions import Permission
from app.schemas.agent_tool import (
    AgentToolName, ToolArguments, GetAccountsArguments,
    GetAccountBalanceArguments, GetBeneficiariesArguments,
    GetTransactionHistoryArguments, GetTransactionStatusArguments,
    InitiateTransferArguments,
)
from app.schemas.agent_tool_result import (
    ToolSuccess, ToolFailure, AccountsSuccess, BalanceSuccess,
    BeneficiariesSuccess, HistorySuccess, TransactionStatusSuccess,
    InitiateTransferSuccess,
)
from app.services.account_service import AccountService
from app.services.beneficiary_service import BeneficiaryService
from app.services.transaction_history_service import TransactionHistoryService
from app.services.transfer_service import TransferService


class ToolAccess(str, Enum):
    READ = 'READ'
    WRITE = 'WRITE'


@dataclass(frozen=True, slots=True)
class ToolDefinition:
    name: AgentToolName
    argument_model: type[ToolArguments]
    success_model: type[ToolSuccess]
    service_type: type[AccountService | BeneficiaryService | TransactionHistoryService | TransferService]
    handler: Callable[..., ToolSuccess | ToolFailure]
    permission: Permission
    access: ToolAccess

    @property
    def required_permissions(self) -> frozenset[Permission]:
        return frozenset((Permission.AGENT_USE, self.permission))

    @property
    def requires_idempotency_key(self) -> bool:
        return self.access is ToolAccess.WRITE


# No mutable backing dictionary is retained; no registration or override API.
_BANKING_TOOL_REGISTRY: Mapping[AgentToolName, ToolDefinition] = MappingProxyType({
    AgentToolName.GET_ACCOUNTS: ToolDefinition(
        AgentToolName.GET_ACCOUNTS, GetAccountsArguments, AccountsSuccess,
        AccountService, get_accounts, Permission.ACCOUNT_READ, ToolAccess.READ,
    ),
    AgentToolName.GET_ACCOUNT_BALANCE: ToolDefinition(
        AgentToolName.GET_ACCOUNT_BALANCE, GetAccountBalanceArguments, BalanceSuccess,
        AccountService, get_account_balance, Permission.ACCOUNT_READ, ToolAccess.READ,
    ),
    AgentToolName.GET_BENEFICIARIES: ToolDefinition(
        AgentToolName.GET_BENEFICIARIES, GetBeneficiariesArguments, BeneficiariesSuccess,
        BeneficiaryService, get_beneficiaries, Permission.BENEFICIARY_READ, ToolAccess.READ,
    ),
    AgentToolName.GET_TRANSACTION_HISTORY: ToolDefinition(
        AgentToolName.GET_TRANSACTION_HISTORY, GetTransactionHistoryArguments, HistorySuccess,
        TransactionHistoryService, get_transaction_history, Permission.TRANSACTION_READ, ToolAccess.READ,
    ),
    AgentToolName.GET_TRANSACTION_STATUS: ToolDefinition(
        AgentToolName.GET_TRANSACTION_STATUS, GetTransactionStatusArguments, TransactionStatusSuccess,
        TransactionHistoryService, get_transaction_status, Permission.TRANSACTION_READ, ToolAccess.READ,
    ),
    AgentToolName.INITIATE_TRANSFER: ToolDefinition(
        AgentToolName.INITIATE_TRANSFER, InitiateTransferArguments, InitiateTransferSuccess,
        TransferService, initiate_transfer, Permission.TRANSFER_INITIATE, ToolAccess.WRITE,
    ),
})


def get_tool_definition(name: AgentToolName) -> ToolDefinition:
    """Resolve an already validated enum; lookup is not authorization."""
    # AgentToolName subclasses str, so plain strings must be rejected explicitly.
    if type(name) is not AgentToolName:
        raise ValueError('Invalid banking tool name.')
    definition = _BANKING_TOOL_REGISTRY.get(name)
    if definition is None:
        raise ValueError('Invalid banking tool name.')
    return definition


def list_tool_definitions() -> tuple[ToolDefinition, ...]:
    """Return immutable backend metadata in the static declaration order."""
    return tuple(_BANKING_TOOL_REGISTRY.values())
