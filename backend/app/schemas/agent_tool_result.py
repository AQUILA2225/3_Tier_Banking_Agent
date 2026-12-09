from decimal import Decimal
from enum import Enum
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StrictBool, model_validator

from app.models import AccountType, AccountStatus, TransactionStatus
from app.schemas.agent_chat import ResponseUUID
from app.schemas.agent_tool import AgentToolName
from app.schemas.beneficiary import MaskedAccountNumber


class ResultModel(BaseModel):
    model_config = ConfigDict(frozen=True, extra='forbid', strict=True,
                            hide_input_in_errors=True, revalidate_instances='always')


Balance = Annotated[Decimal, Field(ge=0, max_digits=18, decimal_places=2, allow_inf_nan=False)]
Amount = Annotated[Decimal, Field(gt=0, max_digits=18, decimal_places=2, allow_inf_nan=False)]


class AccountSummary(ResultModel):
    account_id: ResponseUUID
    masked_account_number: MaskedAccountNumber
    account_type: AccountType
    status: AccountStatus
    balance: Balance
    currency: Literal['INR']


class BeneficiarySummary(ResultModel):
    beneficiary_id: ResponseUUID
    masked_account_number: MaskedAccountNumber
    is_active: StrictBool


class TransactionSummary(ResultModel):
    transaction_id: ResponseUUID
    amount: Amount
    currency: Literal['INR']
    status: TransactionStatus


class GetAccountsResult(ResultModel):
    accounts: tuple[AccountSummary, ...] = Field(max_length=100)

    @model_validator(mode='after')
    def unique_accounts(self):
        if len({x.account_id for x in self.accounts}) != len(self.accounts):
            raise ValueError('Duplicate accounts.')
        return self


class GetAccountBalanceResult(ResultModel):
    account: AccountSummary


class GetBeneficiariesResult(ResultModel):
    beneficiaries: tuple[BeneficiarySummary, ...] = Field(max_length=100)

    @model_validator(mode='after')
    def unique_beneficiaries(self):
        if len({x.beneficiary_id for x in self.beneficiaries}) != len(self.beneficiaries):
            raise ValueError('Duplicate beneficiaries.')
        return self


class GetTransactionHistoryResult(ResultModel):
    transactions: tuple[TransactionSummary, ...] = Field(max_length=100)
    total: int = Field(ge=0)
    limit: int = Field(ge=1, le=100)
    offset: int = Field(ge=0, le=10000)

    @model_validator(mode='after')
    def validate_page(self):
        if len(self.transactions) != min(self.limit, max(self.total - self.offset, 0)):
            raise ValueError('Inconsistent transaction pagination.')
        if len({x.transaction_id for x in self.transactions}) != len(self.transactions):
            raise ValueError('Duplicate transactions.')
        return self


class GetTransactionStatusResult(ResultModel):
    transaction: TransactionSummary


class InitiateTransferResult(ResultModel):
    transaction: TransactionSummary


class ToolErrorCode(str, Enum):
    INVALID_ARGUMENTS = 'INVALID_ARGUMENTS'
    ACCESS_DENIED = 'ACCESS_DENIED'
    NOT_FOUND = 'NOT_FOUND'
    CONFLICT = 'CONFLICT'
    TOOL_UNAVAILABLE = 'TOOL_UNAVAILABLE'
    INTERNAL_ERROR = 'INTERNAL_ERROR'


class ToolSuccess(ResultModel):
    request_id: ResponseUUID
    status: Literal['SUCCESS'] = 'SUCCESS'


class AccountsSuccess(ToolSuccess):
    tool_name: Literal[AgentToolName.GET_ACCOUNTS]
    data: GetAccountsResult


class BalanceSuccess(ToolSuccess):
    tool_name: Literal[AgentToolName.GET_ACCOUNT_BALANCE]
    data: GetAccountBalanceResult


class BeneficiariesSuccess(ToolSuccess):
    tool_name: Literal[AgentToolName.GET_BENEFICIARIES]
    data: GetBeneficiariesResult


class HistorySuccess(ToolSuccess):
    tool_name: Literal[AgentToolName.GET_TRANSACTION_HISTORY]
    data: GetTransactionHistoryResult


class TransactionStatusSuccess(ToolSuccess):
    tool_name: Literal[AgentToolName.GET_TRANSACTION_STATUS]
    data: GetTransactionStatusResult


class InitiateTransferSuccess(ToolSuccess):
    tool_name: Literal[AgentToolName.INITIATE_TRANSFER]
    data: InitiateTransferResult


SuccessfulToolResult = Annotated[
    AccountsSuccess | BalanceSuccess | BeneficiariesSuccess | HistorySuccess
    | TransactionStatusSuccess | InitiateTransferSuccess,
    Field(discriminator='tool_name'),
]


class ToolFailure(ResultModel):
    request_id: ResponseUUID
    tool_name: AgentToolName
    status: Literal['FAILURE'] = 'FAILURE'
    error_code: ToolErrorCode


AgentToolResult = Annotated[SuccessfulToolResult | ToolFailure, Field(discriminator='status')]
