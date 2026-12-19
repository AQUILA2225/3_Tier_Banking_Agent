"""Read-only account retrieval through the existing banking service."""
from uuid import UUID

from app.schemas.account import AccountListResponse, AccountResponse
from app.schemas.agent_context import AgentExecutionContext
from app.schemas.agent_error import AgentErrorCode, AgentException
from app.schemas.agent_tool import AgentToolName, GetAccountsArguments
from app.schemas.agent_tool_result import (
    AccountSummary, AccountsSuccess, GetAccountsResult, ToolErrorCode, ToolFailure,
)
from app.services.account_service import AccountService

def get_accounts(*, context: AgentExecutionContext, arguments: GetAccountsArguments,
                service: AccountService) -> AccountsSuccess | ToolFailure:
    """Internal handler; authentication and mandatory auditing belong to the executor."""
    if type(context) is not AgentExecutionContext or any(
        type(value) is not UUID or value.int == 0
        for value in (context.user_id, context.request_id, context.conversation_id)
    ):
        raise AgentException(AgentErrorCode.ACCESS_DENIED)

    def failure(code: ToolErrorCode) -> ToolFailure:
        return ToolFailure(request_id=context.request_id,
                           tool_name=AgentToolName.GET_ACCOUNTS, error_code=code)

    try:
        if context.allows_tool(AgentToolName.GET_ACCOUNTS) is not True:
            return failure(ToolErrorCode.ACCESS_DENIED)
        if type(arguments) is not GetAccountsArguments or vars(arguments) or arguments.model_extra:
            return failure(ToolErrorCode.INVALID_ARGUMENTS)
        GetAccountsArguments.model_validate(arguments)
    except Exception:
        return failure(ToolErrorCode.INTERNAL_ERROR)

    try:
        response = service.list_accounts(user_id=context.user_id)
        if type(response) is not AccountListResponse or type(response.accounts) is not tuple or len(response.accounts) > 100:
            return failure(ToolErrorCode.INTERNAL_ERROR)
        summaries = []
        for account in response.accounts:
            if type(account) is not AccountResponse:
                return failure(ToolErrorCode.INTERNAL_ERROR)
            number = account.account_number
            # Never expose the entire number, including unusually short numbers.
            if type(number) is not str or not number.isascii() or not number.isdigit() or not 5 <= len(number) <= 20:
                return failure(ToolErrorCode.INTERNAL_ERROR)
            summaries.append(AccountSummary(
                account_id=account.id, masked_account_number='****' + number[-4:],
                account_type=account.account_type, status=account.status,
                balance=account.balance, currency=account.currency,
            ))
        return AccountsSuccess(request_id=context.request_id,
                            tool_name=AgentToolName.GET_ACCOUNTS,
                            data=GetAccountsResult(accounts=tuple(summaries)))
    except Exception:
        return failure(ToolErrorCode.INTERNAL_ERROR)
